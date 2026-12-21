# 错误透传分支台账

按[执行计划](../development/error-branch-plan.md)维护。每行只记录这一分支的证据。编号前缀与[原检查点](error-propagation-20261221.md)一致。

## 第二轮汇总

应用基线 `881fe88`，媒体 `905fabf`、运行流 `df0669f`、工作区 `603f3ce`。逐行核对当前行为与测试输出。
[验证说明与发布记录](error-branch-results.md)列明环境、修复前后差异、回归和限制。
[静态候选处置表](error-static-review.tsv)保存初始路径、行号、分类和审查理由。
每项关闭指所列断言有证据。它不意味着每种组合都经过生产故障注入。首批原始记录按旧基线保留，当前结果见每项首段和发布记录。

本轮 233 个场景逐项复核，233 项在记录的边界内关闭，0 项局部验证。

## 第 1 批

| 编号 | 入口 | 场景 | 状态 | 证据 |
| --- | --- | --- | --- | --- |
| A01.01 | 登录与注册 | 错误凭据与登录限流 | 已关闭 | [记录](#r-a01-01) |
| A01.02 | 登录与注册 | 入口禁注册与已有登录态 | 已关闭 | [记录](#r-a01-02) |
| A01.03 | 登录与注册 | 注册事务回滚与同一身份补查 | 已关闭 | [记录](#r-a01-03) |
| A01.04 | 登录与注册 | 过期会话、跨所有者和 202 终态 | 已关闭 | [记录](#r-a01-04) |
| A02.01 | 入口容量 | 同类满载下创建次数为零 | 已关闭 | [记录](#r-a02-01) |
| A02.02 | 入口容量 | 控制类独立放行 | 已关闭 | [记录](#r-a02-02) |
| A02.03 | 入口容量 | 代理透传 429、等待秒数和请求号 | 已关闭 | [记录](#r-a02-03) |
| A02.04 | 入口容量 | 聊天、任务页显示等待建议 | 已关闭 | [记录](#r-a02-04) |

## 第 2 批

| 编号 | 入口 | 场景 | 状态 | 证据 |
| --- | --- | --- | --- | --- |
| A03.01 | 新建消息 | 会话已建而创轮失败 | 已关闭 | [记录](#r-a03-01) |
| A03.02 | 新建消息 | 已入库丢回执、刷新重发 | 已关闭 | [记录](#r-a03-02) |
| A03.03 | 新建消息 | 成功后列表刷新失败 | 已关闭 | [记录](#r-a03-03) |
| A03.04 | 新建消息 | 编辑内容或附件后键隔离 | 已关闭 | [记录](#r-a03-04) |
| A04.01 | 追加消息 | 明确拒收转排队 | 已关闭 | [记录](#r-a04-01) |
| A04.02 | 追加消息 | Runtime 已收但回执未知 | 已关闭 | [记录](#r-a04-02) |
| A04.03 | 追加消息 | 原轮结束后跨刷新重发 | 已关闭 | [记录](#r-a04-03) |
| A04.04 | 追加消息 | 并发追加与附件重名 | 已关闭 | [记录](#r-a04-04) |
| A05.01 | 交互答复 | 过期和越权拒绝 | 已关闭 | [记录](#r-a05-01) |
| A05.02 | 交互答复 | 提交后断连与重复确认 | 已关闭 | [记录](#r-a05-02) |
| A05.03 | 交互答复 | 响应租约失效接管 | 已关闭 | [记录](#r-a05-03) |
| A05.04 | 交互答复 | 刷新后卡片与终态一致 | 已关闭 | [记录](#r-a05-04) |
| A06.01 | 暂停恢复 | 部分参与者暂停失败 | 已关闭 | [记录](#r-a06-01) |
| A06.02 | 暂停恢复 | 旧代次迟到确认 | 已关闭 | [记录](#r-a06-02) |
| A06.03 | 暂停恢复 | 恢复依赖不可用 | 已关闭 | [记录](#r-a06-03) |
| A06.04 | 暂停恢复 | 重复恢复不新建执行 | 已关闭 | [记录](#r-a06-04) |
| A07.01 | 删除归档 | 远端义务未完成时拒绝 | 已关闭 | [记录](#r-a07-01) |
| A07.02 | 删除归档 | 原身份重试与并发删除 | 已关闭 | [记录](#r-a07-02) |
| A07.03 | 删除归档 | 已提交先隐藏、清理失败保留归属 | 已关闭 | [记录](#r-a07-03) |
| A07.04 | 删除归档 | 归档恢复所有权 | 已关闭 | [记录](#r-a07-04) |
| A08.01 | 私有 Skill | 公共及他人条目拒删 | 已关闭 | [记录](#r-a08-01) |
| A08.02 | 私有 Skill | 导入耗尽与版本冲突 | 已关闭 | [记录](#r-a08-02) |
| A08.03 | 私有 Skill | 删除与迟到发布竞态 | 已关闭 | [记录](#r-a08-03) |
| A08.04 | 私有 Skill | 已冻结轮和下一轮读取隔离 | 已关闭 | [记录](#r-a08-04) |

## 第 3 批

| 编号 | 入口 | 场景 | 状态 | 证据 |
| --- | --- | --- | --- | --- |
| D01.01 | Job 预检 | 模型能力不匹配 | 已关闭 | [记录](#r-d01-01) |
| D01.02 | Job 预检 | 输出契约与依赖缺失 | 已关闭 | [记录](#r-d01-02) |
| D01.03 | Job 预检 | 确认前后能力变化 | 已关闭 | [记录](#r-d01-03) |
| D01.04 | Job 预检 | 拒绝不创建外部工作 | 已关闭 | [记录](#r-d01-04) |
| D02.01 | Job 提交 | 发送前拒绝 | 已关闭 | [记录](#r-d02-01) |
| D02.02 | Job 提交 | 发送后无回执 | 已关闭 | [记录](#r-d02-02) |
| D02.03 | Job 提交 | 已受理落库失败 | 已关闭 | [记录](#r-d02-03) |
| D02.04 | Job 提交 | 接管时只核对原执行 | 已关闭 | [记录](#r-d02-04) |
| D03.01 | Job 查询 | 原句柄查询超时 | 已关闭 | [记录](#r-d03-01) |
| D03.02 | Job 查询 | 鉴权失效与未知状态 | 已关闭 | [记录](#r-d03-02) |
| D03.03 | Job 查询 | 租约切换保留已受理代次 | 已关闭 | [记录](#r-d03-03) |
| D03.04 | Job 查询 | 轮询耗尽不重提 | 已关闭 | [记录](#r-d03-04) |
| E01.01 | 媒体确认 | 单项无权或到期 | 已关闭 | [记录](#r-e01-01) |
| E01.02 | 媒体确认 | 混合批次原子拒绝 | 已关闭 | [记录](#r-e01-02) |
| E01.03 | 媒体确认 | 同批并发确认 | 已关闭 | [记录](#r-e01-03) |
| E01.04 | 媒体确认 | 撤销与提交竞态 | 已关闭 | [记录](#r-e01-04) |
| E02.01 | 引用发布 | 素材读取拒绝 | 已关闭 | [记录](#r-e02-01) |
| E02.02 | 引用发布 | 上传丢回执 | 已关闭 | [记录](#r-e02-02) |
| E02.03 | 引用发布 | 激活限流跨重启 | 已关闭 | [记录](#r-e02-03) |
| E02.04 | 引用发布 | 错身份缓存不得复用 | 已关闭 | [记录](#r-e02-04) |
| E03.01 | Ark 图片 | 业务拒绝与 HTTP 状态冲突 | 已关闭 | [记录](#r-e03-01) |
| E03.02 | Ark 图片 | 非 JSON 和错误成果并存 | 已关闭 | [记录](#r-e03-02) |
| E03.03 | Ark 图片 | 同步响应丢失 | 已关闭 | [记录](#r-e03-03) |
| E03.04 | Ark 图片 | 公开原因去敏 | 已关闭 | [记录](#r-e03-04) |
| E04.01 | Ark 视频 | 创建缺 ID | 已关闭 | [记录](#r-e04-01) |
| E04.02 | Ark 视频 | 受理后查询超时 | 已关闭 | [记录](#r-e04-02) |
| E04.03 | Ark 视频 | 原句柄过期或审核拒绝 | 已关闭 | [记录](#r-e04-03) |
| E04.04 | Ark 视频 | 取消与迟到成功 | 已关闭 | [记录](#r-e04-04) |
| E05.01 | HappyWan | 模式及素材拒绝 | 已关闭 | [记录](#r-e05-01) |
| E05.02 | HappyWan | 提交断连和矛盾 ID | 已关闭 | [记录](#r-e05-02) |
| E05.03 | HappyWan | 轮询损坏到期 | 已关闭 | [记录](#r-e05-03) |
| E05.04 | HappyWan | 迟到结果与原任务关联 | 已关闭 | [记录](#r-e05-04) |
| E06.01 | PixVerse 上传 | 图片上传返回错类型 | 已关闭 | [记录](#r-e06-01) |
| E06.02 | PixVerse 上传 | 音视频上传限流 | 已关闭 | [记录](#r-e06-02) |
| E06.03 | PixVerse 上传 | 多素材部分成功后断开 | 已关闭 | [记录](#r-e06-03) |
| E06.04 | PixVerse 上传 | 无有效素材不得生成 | 已关闭 | [记录](#r-e06-04) |
| E07.01 | PixVerse 创建 | 余额、权限和输入拒绝 | 已关闭 | [记录](#r-e07-01) |
| E07.02 | PixVerse 创建 | 带业务码的 5xx | 已关闭 | [记录](#r-e07-02) |
| E07.03 | PixVerse 创建 | 空 200 与冲突 ID | 已关闭 | [记录](#r-e07-03) |
| E07.04 | PixVerse 创建 | 退避耗尽和二次领取 | 已关闭 | [记录](#r-e07-04) |
| E08.01 | PixVerse 查询 | 缺失或错配 ID | 已关闭 | [记录](#r-e08-01) |
| E08.02 | PixVerse 查询 | 布尔或未知状态 | 已关闭 | [记录](#r-e08-02) |
| E08.03 | PixVerse 查询 | 超窗及错误下载地址 | 已关闭 | [记录](#r-e08-03) |
| E08.04 | PixVerse 查询 | 取消期间错任务回执 | 已关闭 | [记录](#r-e08-04) |

## 第 4 批

| 编号 | 入口 | 场景 | 状态 | 证据 |
| --- | --- | --- | --- | --- |
| E09.01 | MiniMax | 克隆回执丢失 | 已关闭 | [记录](#r-e09-01) |
| E09.02 | MiniMax | 原声音身份核对 | 已关闭 | [记录](#r-e09-02) |
| E09.03 | MiniMax | 生成失败和限流 | 已关闭 | [记录](#r-e09-03) |
| E09.04 | MiniMax | 音频包为空、缺项或损坏 | 已关闭 | [记录](#r-e09-04) |
| E10.01 | Tripo | 限流耗尽 | 已关闭 | [记录](#r-e10-01) |
| E10.02 | Tripo | 成功体无任务号 | 已关闭 | [记录](#r-e10-02) |
| E10.03 | Tripo | 过期与封禁分类 | 已关闭 | [记录](#r-e10-03) |
| E10.04 | Tripo | 多文件部分下载 | 已关闭 | [记录](#r-e10-04) |
| E11.01 | 图像分层 | 提交明确拒绝 | 已关闭 | [记录](#r-e11-01) |
| E11.02 | 图像分层 | 并发重新领取 | 已关闭 | [记录](#r-e11-02) |
| E11.03 | 图像分层 | 错误模型句柄 | 已关闭 | [记录](#r-e11-03) |
| E11.04 | 图像分层 | 跨所有者产物拒绝 | 已关闭 | [记录](#r-e11-04) |
| E12.01 | 成品下载 | 连接中断和响应过大 | 已关闭 | [记录](#r-e12-01) |
| E12.02 | 成品下载 | MIME 与摘要不符 | 已关闭 | [记录](#r-e12-02) |
| E12.03 | 成品下载 | 存储写入拒绝 | 已关闭 | [记录](#r-e12-03) |
| E12.04 | 成品下载 | 对象已存登记失败 | 已关闭 | [记录](#r-e12-04) |
| E13.01 | 直接媒体续轮 | 整批失败 | 已关闭 | [记录](#r-e13-01) |
| E13.02 | 直接媒体续轮 | 部分成功 | 已关闭 | [记录](#r-e13-02) |
| E13.03 | 直接媒体续轮 | 迟到结果重开 | 已关闭 | [记录](#r-e13-03) |
| E13.04 | 直接媒体续轮 | 核对模型实际输入与详情 | 已关闭 | [记录](#r-e13-04) |
| E14.01 | 委派媒体 | 来源丢失与暂时不可读 | 已关闭 | [记录](#r-e14-01) |
| E14.02 | 委派媒体 | 来源未终态 | 已关闭 | [记录](#r-e14-02) |
| E14.03 | 委派媒体 | 提交后 ACK 丢失 | 已关闭 | [记录](#r-e14-03) |
| E14.04 | 委派媒体 | 重复投递不重建输出 | 已关闭 | [记录](#r-e14-04) |
| E15.01 | 迟到核对 | 长期未决 | 已关闭 | [记录](#r-e15-01) |
| E15.02 | 迟到核对 | 迟到成功 | 已关闭 | [记录](#r-e15-02) |
| E15.03 | 迟到核对 | 迟到明确失败 | 已关闭 | [记录](#r-e15-03) |
| E15.04 | 迟到核对 | 用户已变更需求或取消 | 已关闭 | [记录](#r-e15-04) |
| D08.01 | Job 收集 | 外部成功但下载断开 | 已关闭 | [记录](#r-d08-01) |
| D08.02 | Job 收集 | 缺成果和校验失败 | 已关闭 | [记录](#r-d08-02) |
| D08.03 | Job 收集 | 落库成功丢确认 | 已关闭 | [记录](#r-d08-03) |
| D08.04 | Job 收集 | 重启只收集不重新执行 | 已关闭 | [记录](#r-d08-04) |
| D09.01 | 超时取消 | 受理前取消 | 已关闭 | [记录](#r-d09-01) |
| D09.02 | 超时取消 | 受理后取消无回执 | 已关闭 | [记录](#r-d09-02) |
| D09.03 | 超时取消 | 取消与成功竞态 | 已关闭 | [记录](#r-d09-03) |
| D09.04 | 超时取消 | 旧租约超时不得取消新工作 | 已关闭 | [记录](#r-d09-04) |
| D10.01 | 父轮续接 | 多成员部分失败 | 已关闭 | [记录](#r-d10-01) |
| D10.02 | 父轮续接 | 续轮入库后断连 | 已关闭 | [记录](#r-d10-02) |
| D10.03 | 父轮续接 | 与用户排队消息排序 | 已关闭 | [记录](#r-d10-03) |
| D10.04 | 父轮续接 | 模型收到的原因与原句柄 | 已关闭 | [记录](#r-d10-04) |

## 第 5 批

| 编号 | 入口 | 场景 | 状态 | 证据 |
| --- | --- | --- | --- | --- |
| B01.01 | 主沙箱 | 分配前容量不足 | 已关闭 | [记录](#r-b01-01) |
| B01.02 | 主沙箱 | 云端创建结果未知 | 已关闭 | [记录](#r-b01-02) |
| B01.03 | 主沙箱 | 观测失败与空结果区别 | 已关闭 | [记录](#r-b01-03) |
| B01.04 | 主沙箱 | 接管后不新建 | 已关闭 | [记录](#r-b01-04) |
| B02.01 | 子沙箱 | 等待方断连 | 已关闭 | [记录](#r-b02-01) |
| B02.02 | 子沙箱 | 分配调度器重启 | 已关闭 | [记录](#r-b02-02) |
| B02.03 | 子沙箱 | 旧代次晚到写入 | 已关闭 | [记录](#r-b02-03) |
| B02.04 | 子沙箱 | 回收失败保留容量 | 已关闭 | [记录](#r-b02-04) |
| B03.01 | 阿里云句柄 | 元数据查询断连 | 已关闭 | [记录](#r-b03-01) |
| B03.02 | 阿里云句柄 | 凭证与模板不匹配 | 已关闭 | [记录](#r-b03-02) |
| B03.03 | 阿里云句柄 | 权威不存在与瞬时空列表 | 已关闭 | [记录](#r-b03-03) |
| B03.04 | 阿里云句柄 | 续期安全窗 | 已关闭 | [记录](#r-b03-04) |
| B04.01 | 持久目录 | 未就绪降级到快照 | 已关闭 | [记录](#r-b04-01) |
| B04.02 | 持久目录 | 创建结果未知 | 已关闭 | [记录](#r-b04-02) |
| B04.03 | 持久目录 | 扩容与删除并发 | 已关闭 | [记录](#r-b04-03) |
| B04.04 | 持久目录 | 旧结果不得复活挂载 | 已关闭 | [记录](#r-b04-04) |
| B05.01 | Runtime 启动 | 安装包摘要失配 | 已关闭 | [记录](#r-b05-01) |
| B05.02 | Runtime 启动 | 启动冲突与临时代理错误 | 已关闭 | [记录](#r-b05-02) |
| B05.03 | Runtime 启动 | 启动超时未受理 | 已关闭 | [记录](#r-b05-03) |
| B05.04 | Runtime 启动 | 错误版本禁止接管 | 已关闭 | [记录](#r-b05-04) |
| B06.01 | 工作区恢复 | 对象缺失与摘要不符 | 已关闭 | [记录](#r-b06-01) |
| B06.02 | 工作区恢复 | 分片乱序、断连和重试耗尽 | 已关闭 | [记录](#r-b06-02) |
| B06.03 | 工作区恢复 | 原生会话损坏回退 | 已关闭 | [记录](#r-b06-03) |
| B06.04 | 工作区恢复 | 原快照指针不丢失 | 已关闭 | [记录](#r-b06-04) |
| B07.01 | 附件与项目文件 | 上传体积和路径拒绝 | 已关闭 | [记录](#r-b07-01) |
| B07.02 | 附件与项目文件 | 分片及提交各丢回执 | 已关闭 | [记录](#r-b07-02) |
| B07.03 | 附件与项目文件 | 传输耗尽时未启动模型 | 已关闭 | [记录](#r-b07-03) |
| B07.04 | 附件与项目文件 | 进度与最终对象一致 | 已关闭 | [记录](#r-b07-04) |
| B08.01 | 懒读与发布 | 缓存内容损坏 | 已关闭 | [记录](#r-b08-01) |
| B08.02 | 懒读与发布 | 并发读取与范围缺失 | 已关闭 | [记录](#r-b08-02) |
| B08.03 | 懒读与发布 | 发布已提交未确认 | 已关闭 | [记录](#r-b08-03) |
| B08.04 | 懒读与发布 | 重启后仅清理已确认版本 | 已关闭 | [记录](#r-b08-04) |
| B09.01 | 预览与终端 | 越权和占用中拒绝 | 已关闭 | [记录](#r-b09-01) |
| B09.02 | 预览与终端 | 端口监听但服务未就绪 | 已关闭 | [记录](#r-b09-02) |
| B09.03 | 预览与终端 | 终端断线及重放 | 已关闭 | [记录](#r-b09-03) |
| B09.04 | 预览与终端 | 授权到期与控制权释放 | 已关闭 | [记录](#r-b09-04) |

## 第 6 批

| 编号 | 入口 | 场景 | 状态 | 证据 |
| --- | --- | --- | --- | --- |
| C01.01 | 模型网关 | 鉴权及预算拒绝 | 已关闭 | [记录](#r-c01-01) |
| C01.02 | 模型网关 | 限流与协议不兼容区分 | 已关闭 | [记录](#r-c01-02) |
| C01.03 | 模型网关 | 流中断及用量结算 | 已关闭 | [记录](#r-c01-03) |
| C01.04 | 模型网关 | 错误健康状态恢复 | 已关闭 | [记录](#r-c01-04) |
| C02.01 | Codex | 启动前依赖失败 | 已关闭 | [记录](#r-c02-01) |
| C02.02 | Codex | 已接收输入后恢复失败 | 已关闭 | [记录](#r-c02-02) |
| C02.03 | Codex | 工具错误与进程异常退出 | 已关闭 | [记录](#r-c02-03) |
| C02.04 | Codex | 无终帧与重连 | 已关闭 | [记录](#r-c02-04) |
| C03.01 | Claude | 鉴权与协议异常 | 已关闭 | [记录](#r-c03-01) |
| C03.02 | Claude | 错误 result 帧 | 已关闭 | [记录](#r-c03-02) |
| C03.03 | Claude | 部分输出后断流 | 已关闭 | [记录](#r-c03-03) |
| C03.04 | Claude | 非公开帧过滤与恢复 | 已关闭 | [记录](#r-c03-04) |
| C04.01 | DeepSeek | 上下文与输入预算拒绝 | 已关闭 | [记录](#r-c04-01) |
| C04.02 | DeepSeek | 错误终帧和非零退出 | 已关闭 | [记录](#r-c04-02) |
| C04.03 | DeepSeek | 会话恢复时安全指令 | 已关闭 | [记录](#r-c04-03) |
| C04.04 | DeepSeek | 重复文本与工具事件 | 已关闭 | [记录](#r-c04-04) |
| C05.01 | 工具调用 | 参数与权限拒绝 | 已关闭 | [记录](#r-c05-01) |
| C05.02 | 工具调用 | CLI 非零退出及超时 | 已关闭 | [记录](#r-c05-02) |
| C05.03 | 工具调用 | 输出截断与敏感字段 | 已关闭 | [记录](#r-c05-03) |
| C05.04 | 工具调用 | 模型和用户各自可见原因 | 已关闭 | [记录](#r-c05-04) |
| C06.01 | 事件流 | 损坏记录与半截尾部 | 已关闭 | [记录](#r-c06-01) |
| C06.02 | 事件流 | 持久化前断流不确认 | 已关闭 | [记录](#r-c06-02) |
| C06.03 | 事件流 | 重复序号及错序 | 已关闭 | [记录](#r-c06-03) |
| C06.04 | 事件流 | 浏览器重连后无串轮 | 已关闭 | [记录](#r-c06-04) |
| D04.01 | Child | 依赖不满足进入阻塞 | 已关闭 | [记录](#r-d04-01) |
| D04.02 | Child | 准备失败与沙箱缺失 | 已关闭 | [记录](#r-d04-02) |
| D04.03 | Child | 已受理后重连 | 已关闭 | [记录](#r-d04-03) |
| D04.04 | Child | 子失败传父轮 | 已关闭 | [记录](#r-d04-04) |
| D05.01 | Reviewer | 候选摘要变化 | 已关闭 | [记录](#r-d05-01) |
| D05.02 | Reviewer | 裁决格式损坏 | 已关闭 | [记录](#r-d05-02) |
| D05.03 | Reviewer | 强制和可选审核失败 | 已关闭 | [记录](#r-d05-03) |
| D05.04 | Reviewer | 迟到结果不得越过门禁 | 已关闭 | [记录](#r-d05-04) |
| D06.01 | 受控执行 | 输入业务拒绝 | 已关闭 | [记录](#r-d06-01) |
| D06.02 | 受控执行 | 资源与环境故障 | 已关闭 | [记录](#r-d06-02) |
| D06.03 | 受控执行 | 执行超时和取消 | 已关闭 | [记录](#r-d06-03) |
| D06.04 | 受控执行 | 部分成果收集失败 | 已关闭 | [记录](#r-d06-04) |
| D07.01 | GPU 调度 | 无可用容量 | 已关闭 | [记录](#r-d07-01) |
| D07.02 | GPU 调度 | 节点失联 | 已关闭 | [记录](#r-d07-02) |
| D07.03 | GPU 调度 | 租约过期进程仍存 | 已关闭 | [记录](#r-d07-03) |
| D07.04 | GPU 调度 | UUID 与代次错配拒绝 | 已关闭 | [记录](#r-d07-04) |

## 第 7 批

| 编号 | 入口 | 场景 | 状态 | 证据 |
| --- | --- | --- | --- | --- |
| G01.01 | 签名任务 | 签名过期及所有者错配 | 已关闭 | [记录](#r-g01-01) |
| G01.02 | 签名任务 | 冷缓存 202 和热缓存 304 | 已关闭 | [记录](#r-g01-02) |
| G01.03 | 签名任务 | 旧代次覆盖保护 | 已关闭 | [记录](#r-g01-03) |
| G01.04 | 签名任务 | 未决变终态后刷新 | 已关闭 | [记录](#r-g01-04) |
| G01.05 | 任务结果 | 终态已到，单独获取结果失败 | 已关闭 | [记录](#r-g01-05) |
| G02.01 | 任务代理 | 连接前切换副本 | 已关闭 | [记录](#r-g02-01) |
| G02.02 | 任务代理 | 写出后断连不盲重发 | 已关闭 | [记录](#r-g02-02) |
| G02.03 | 任务代理 | 限流与上游编号 | 已关闭 | [记录](#r-g02-03) |
| G02.04 | 任务代理 | HTML 网关失败兜底 | 已关闭 | [记录](#r-g02-04) |
| G03.01 | 执行图 | 同一工作编号一致 | 已关闭 | [记录](#r-g03-01) |
| G03.02 | 执行图 | 已受理与未知副作用 | 已关闭 | [记录](#r-g03-02) |
| G03.03 | 执行图 | 历史翻页与旧快照 | 已关闭 | [记录](#r-g03-03) |
| G03.04 | 执行图 | 桌面移动端对照 | 已关闭 | [记录](#r-g03-04) |
| G04.01 | 公开错误 | 嵌套诊断和多行凭证 | 已关闭 | [记录](#r-g04-01) |
| G04.02 | 公开错误 | 非法码与恶意字段 | 已关闭 | [记录](#r-g04-02) |
| G04.03 | 公开错误 | 多字节截断 | 已关闭 | [记录](#r-g04-03) |
| G04.04 | 公开错误 | 日志与模型出口独立核对 | 已关闭 | [记录](#r-g04-04) |
| G05.01 | 通知恢复 | Redis 静默和断连 | 已关闭 | [记录](#r-g05-01) |
| G05.02 | 通知恢复 | 数据库重放 | 已关闭 | [记录](#r-g05-02) |
| G05.03 | 通知恢复 | 旧增量晚到 | 已关闭 | [记录](#r-g05-03) |
| G05.04 | 通知恢复 | 跨轮切换后不污染 | 已关闭 | [记录](#r-g05-04) |
| G06.01 | 数据库迁移 | 旧结构识别 | 已关闭 | [记录](#r-g06-01) |
| G06.02 | 数据库迁移 | 缺检查约束定位 | 已关闭 | [记录](#r-g06-02) |
| G06.03 | 数据库迁移 | 中途失败回滚 | 已关闭 | [记录](#r-g06-03) |
| G06.04 | 数据库迁移 | 幂等重跑保留会话 | 已关闭 | [记录](#r-g06-04) |

## 第 8 批

| 编号 | 入口 | 场景 | 状态 | 证据 |
| --- | --- | --- | --- | --- |
| H01.01 | 站点发布 | 路径和伪造异常码 | 已关闭 | [记录](#r-h01-01) |
| H01.02 | 站点发布 | 暂存权限不足 | 已关闭 | [记录](#r-h01-02) |
| H01.03 | 站点发布 | 激活失败重启 | 已关闭 | [记录](#r-h01-03) |
| H01.04 | 站点发布 | 旧版可见性与回滚 | 已关闭 | [记录](#r-h01-04) |
| H02.01 | 文档预览 | 格式不支持 | 已关闭 | [记录](#r-h02-01) |
| H02.02 | 文档预览 | 转换超时 | 已关闭 | [记录](#r-h02-02) |
| H02.03 | 文档预览 | 缓存损坏 | 已关闭 | [记录](#r-h02-03) |
| H02.04 | 文档预览 | 下载断开保留原件 | 已关闭 | [记录](#r-h02-04) |
| H03.01 | 跨域命令 | 目标事务回滚 | 已关闭 | [记录](#r-h03-01) |
| H03.02 | 跨域命令 | 提交后丢回执 | 已关闭 | [记录](#r-h03-02) |
| H03.03 | 跨域命令 | 重复命令身份冲突 | 已关闭 | [记录](#r-h03-03) |
| H03.04 | 跨域命令 | 单流阻塞与恢复 | 已关闭 | [记录](#r-h03-04) |
| H04.01 | 持久清理 | 主失败和清理失败并存 | 已关闭 | [记录](#r-h04-01) |
| H04.02 | 持久清理 | 凭证撤销与删除先后 | 已关闭 | [记录](#r-h04-02) |
| H04.03 | 持久清理 | 重启有界重试 | 已关闭 | [记录](#r-h04-03) |
| H04.04 | 持久清理 | 确认不存在后才释放 | 已关闭 | [记录](#r-h04-04) |

## 第 1 批证据及原始观察

2026-12-21，应用基线 `479a6f5`。运行 `.venv/bin/python -m pytest -q tests/test_{auth,sessions,request_admission,user_isolation,task_client}.py`，含新增代理测试共 32 项通过。
浏览器请求层用 Vite 加载实际 `web/src/api.js`，将 fetch 替换为合成 Response。以下均为隔离测试和代码审阅，未对生产帐号或共享入口施压。

### R-A01-01

五次凭据拒绝后同源限流、换源独立。主要入口为 `tests/test_auth.py::test_login_rate_limit_is_scoped_to_source_and_username`。

首次观察（479a6f5） · `services/api/app.py::login` 按来源和规范化用户名计数。`test_login_rate_limit_is_scoped_to_source_and_username` 验证同源五次 401 后第六次 429，换源仍为 401。请求层保留 invalid_credentials、login_rate_limited 及合成请求号。待核多副本计数边界与恢复窗口。

### R-A01-02

入口隔离，已登录重复注册 409 不替换原账户。主要入口为 `tests/test_auth.py::test_direct_registration_migrates_anonymous_threads_and_rotates_identity`。

首次观察（479a6f5） · `register` 在 FRPC 和已登录分支分别于创建意图前返回 403、409。注入 registration_not_available 与 already_authenticated 后请求层分别给出入口限制和已有登录态。待补同一真实浏览器路径的注册按钮状态和账户写入次数。

### R-A01-03

事务故障回滚与丢回执后同身份重查分别通过。主要入口为 `tests/test_auth.py::test_registration_session_insert_failure_rolls_back_account_and_owner_migration`。

首次观察（479a6f5） · `test_registration_session_insert_failure_rolls_back_account_and_owner_migration` 与 `test_registration_response_loss_can_replay_same_credentials` 通过。覆盖会话写入失败回滚和丢响应后重复注册。待核跨域已提交后代理断连及原操作号。

### R-A01-04

会话过期、跨所有者绑定与注册终态重放分开验证。主要入口为 `tests/test_accounts_repository.py::test_persisted_registration_replays_after_frozen_session_expiry`。

首次观察（479a6f5） · `test_signed_browser_session_is_stable_and_tampering_rotates_identity` 和 `test_registration_intent_is_bound_to_one_anonymous_owner` 通过。篡改轮换不代表自然过期。待补 202 轮询途中会话过期、跨所有者读拒绝和最终页面状态。

### R-A02-01

真实 ASGI 路由占满时 429 且线程数为零，释放后可创建。主要入口为 `tests/test_request_admission.py::test_saturation_rejects_before_writing_and_restores_capacity`。

首次观察（479a6f5） · `common/execution/request_admission.py::RequestAdmission.acquire` 在进入业务处理前拒绝等待超时的请求。饱和测试确认 429 和 Retry-After 为 1。待补真实 ASGI 路由调用计数、拒绝时数据库无写入断言。

### R-A02-02

满载未挤占控制名额。主要入口为 `tests/test_request_admission.py::test_saturated_category_fails_fast_without_consuming_other_category`。

首次观察（479a6f5） · `test_saturated_category_fails_fast_without_consuming_other_category` 验证创建类占满时仍能取得控制许可。待核流式响应未结束及连接取消后各类许可归还。

### R-A02-03

单次上游调用并保留 Retry-After、请求号。主要入口为 `tests/test_task_client.py::test_admission_rejection_keeps_wait_and_request_id_without_resubmitting`。

首次观察（479a6f5） · `test_admission_rejection_keeps_wait_and_request_id_without_resubmitting` 经真实 TaskClient ASGI 和模拟上游，验证只发送一次 POST，返回 429、request_capacity_exhausted、Retry-After 为 7、请求号 probe。待补本地入口直接拒绝和反向代理路径。

### R-A02-04

聊天与任务页显示 7 秒建议，登录限流仍独立。主要入口为 `tests/browser_task_mode.cjs`。

**P2，基线已复现。** 聊天与 TaskMode 共用 `web/src/api.js::responseError`。注入上行同一组响应，错误码与请求号保留，文案为“请求暂时无法完成，请重试。（排查编号：probe）”，未携带等待秒数。首次复现到请求层，后续页面复测见下段。与登录限流不同，此处入口尚未接纳业务请求。
修复验收需覆盖合法秒数、缺失及畸形头、普通登录限流、聊天与任务提交。用户能看到容量提示和有效等待建议，不自动重发写请求，不改变轮询间隔。

**修复后复验，`a8e57fb`。** 仅对容量码的 429 解释 1–60 秒的有效等待头，异常头退回通用容量提示。
`web/src/api.test.js` 覆盖异常头、请求次数和登录限流隔离。Chromium 的
`browser_composer_latency.cjs` 和 `browser_task_mode.cjs` 分别验证聊天保留草稿及任务手动重试，
均显示 7 秒和请求号。未在生产制造饱和。

### R-G01-05

自动读取有界，手动恢复不提交任务，旧读取或删除返回不覆盖新选择。主要入口为 `tests/browser_task_result_recovery.cjs`。

**P1，基线已复现。** 静默异常反查命中原 `web/src/TaskMode.jsx:412`。
TaskProjector 默认不含结果，页面拿到 SUCCEEDED 后另读 result。该读取被空 catch 吞掉，
随后终态停止轮询。Chromium 模拟首次返回 503、下次成功，12 秒内状态与结果各读取一次，
无提示，成果未恢复。影响为页面漏展示，无数据丢失证据。

**修复后复验，`a8e57fb`。** 保留终态，结果缺失时不发送可能触发 304 的旧 ETag。
结果请求受当前任务、请求版本和取消信号保护。瞬时失败最多自动重读三次，耗尽后仍可手动读取。
正常轮询周期未改。执行 `tests/browser_task_result_recovery.cjs`，1280 宽时首次 503 后第二次成功，
390 宽时连续四次失败后手动第五次成功，均无 POST，恢复后错误清除。原任务浏览器流程及
自动恢复测试通过。后续增加了切换任务时的旧结果迟到与删除竞态测试，见本节首段。

## 全仓反查起点

基线 `479a6f5`，运行 `.venv/bin/python tests/scan_error_branches.py`。扫描 Git 跟踪的
src Python 及 web/src 非测试 JS、JSX 共 288 个文件，标出 515 处候选。宽泛捕获 242，
静默处理 130，异常文本 90，空返回 61，前端响应判断 6，空 catch 15，空 Promise 处理 12。
标签有重叠。Python 使用 AST，前端使用文本匹配，动态分派及未匹配写法另查。命中不等于缺陷。
以上为首轮起点。第二轮按源位置做了静态分组，详见后文。


## 第二轮逐项证据

编号沿用上表。每条列出主要复跑入口，其他消费者及环境见汇总。

### R-A03-01

会话已存在，创轮 429 保留草稿，未发生隐式重发。主要入口为 `tests/browser_composer_latency.cjs`。

### R-A03-02

真实创建回执丢失后刷新，复用键并查到唯一执行。主要入口为 `tests/browser_composer_latency.cjs`。

### R-A03-03

创轮确认后列表 503，草稿不恢复且清理旧键。主要入口为 `tests/browser_composer_latency.cjs`。

### R-A03-04

附件重名与相同键的输入一致性检查。主要入口为 `tests/test_user_isolation.py::test_chat_existing_same_name_uploads_keep_owner_and_idempotency`。

### R-A04-01

明确拒收后仅写入下一轮一次，断连保留原目标。主要入口为 `tests/browser_composer_latency.cjs`。

### R-A04-02

终态不把未确认投递改为已执行。主要入口为 `tests/test_store.py::test_terminal_turn_keeps_unconfirmed_delivered_input_unknown`。

### R-A04-03

刷新时原轮已消失仍复用原输入端点，另有真实追加重发一条。主要入口为 `tests/browser_composer_latency.cjs`。

### R-A04-04

重叠追加请求仅有一次投递，重名附件依序编号。主要入口为 `tests/test_user_isolation.py::test_overlapping_duplicate_append_has_one_delivery_with_distinct_names`。

### R-A05-01

到期状态提交且答复按所有者隔离。主要入口为 `tests/test_store.py::test_expired_interaction_status_is_committed_before_error`。

### R-A05-02

未知投递不会改回待答或虚报已答。主要入口为 `tests/test_broker.py::test_interaction_unknown_delivery_never_returns_to_pending_or_false_responded`。

### R-A05-03

旧声明过期后仍使用相同身份。主要入口为 `tests/test_store.py::test_interaction_response_claim_expires_and_preserves_idempotency`。

### R-A05-04

真实 Chromium 刷新后等待送达不可修改，再次刷新显示已响应，无重复 POST。主要入口为 `tests/browser_interaction_lock.cjs`。

### R-A06-01

主轮失败与子任务暂停并存，聚合准确标记降级和失败数。主要入口为 `tests/test_thread_pause.py::test_partial_pause_reports_failed_primary_and_frozen_child`。

### R-A06-02

旧主执行和子执行的迟到写均受代次限制。主要入口为 `tests/test_thread_pause.py::test_old_primary_generation_cannot_complete_new_owner_pause`。

### R-A06-03

恢复依赖缺失返回 409 并保持暂停，恢复依赖后同一代次可继续。主要入口为 `tests/test_internal_tasks.py::test_queued_task_can_pause_and_resume_once_under_the_same_id`。

### R-A06-04

暂停幂等，恢复只重新排入原暂停任务。主要入口为 `tests/test_thread_pause.py::test_resume_requeues_only_paused_harness_and_unfences_claims`。

### R-A07-01

真实清理遇到远端义务等待，确认后原删除可提交。主要入口为 `tests/test_domain_lifecycle.py::test_immediate_local_refusal_can_retry_same_identity_after_blocker_clears`。

### R-A07-02

三次并发重删均返回已提交的原操作号，其他所有者为 404。主要入口为 `tests/test_user_isolation.py::test_thread_delete_hides_committed_thread_while_sandbox_cleanup_is_pending`。

### R-A07-03

提交后隐藏直到清理完成。主要入口为 `tests/test_user_isolation.py::test_thread_delete_hides_committed_thread_while_sandbox_cleanup_is_pending`。

### R-A07-04

跨所有者归档和恢复隔离。主要入口为 `tests/test_user_isolation.py::test_thread_archive_and_restore_are_owner_scoped`。

### R-A08-01

私有条目校验与聊天删除确认按所有者限制。主要入口为 `tests/test_user_skills.py::test_chat_skill_delete_approval_is_owner_scoped_and_retry_safe`。

### R-A08-02

耗尽后状态 FAILED，迟到旧工作者无法提交，另有目标版本冲突断言。主要入口为 `tests/test_user_skills.py::test_import_exhaustion_is_terminal_and_rejects_late_worker`。

### R-A08-03

删除压过旧导入结果。主要入口为 `tests/test_user_skills.py::test_private_skill_url_import_claim_recovers_and_delete_supersedes`。

### R-A08-04

本轮冻结、下轮版本与必选使用记录。主要入口为 `tests/test_user_skills.py::test_private_skill_versions_freeze_by_owner_and_required_usage`。

### R-D01-01

Provider 预检拒绝不持久化确认。主要入口为 `tests/test_job_coordinator.py::test_provider_preflight_rejects_before_confirmation_persistence`。

### R-D01-02

未声明校验器在创单前拒绝。主要入口为 `tests/test_job_coordinator.py::test_descriptor_rejects_undeclared_output_validator_before_job_creation`。

### R-D01-03

确认阶段重新检查能力。主要入口为 `tests/test_job_coordinator.py::test_unavailable_descriptor_is_rejected_before_draft_and_rechecked_on_confirm`。

### R-D01-04

本地拒绝不进入未知提交。主要入口为 `tests/test_job_worker.py::test_domain_payload_rejection_before_outbox_is_not_unknown_submission`。

### R-D02-01

受理前保留稳定分类。主要入口为 `tests/test_job_worker.py::test_pre_accept_failure_preserves_stable_domain_error_code`。

### R-D02-02

提交超时不重新创建。主要入口为 `tests/test_job_durability_review10.py::test_timeout_during_submission_is_unknown_and_never_retried`。

### R-D02-03

外部已启动后记录运行状态失败或被取消，保留原预留与执行；另测替换工作者接管。主要入口为 `tests/test_harness_job.py::test_submission_reservation_survives_failure_after_external_start`。

### R-D02-04

原受理执行可接管。主要入口为 `tests/test_job_worker.py::test_full_worker_recovers_accepted_execution_without_resubmission`。

### R-D03-01

状态查询传输异常保留外部执行。主要入口为 `tests/test_job_worker.py::test_transient_status_transport_error_preserves_execution_for_reconcile`。

### R-D03-02

查询鉴权失败和未知结果分别分类，原任务不重提。主要入口为 `tests/test_media_worker.py::test_audio_poll_authentication_failure_is_terminal`。

### R-D03-03

接管轮询保持同一受理身份。主要入口为 `tests/test_job_worker.py::test_recovery_lane_holds_one_generation_while_polling_accepted_job`。

### R-D03-04

已知外部执行不重复提交。主要入口为 `tests/test_job_worker.py::test_external_handle_is_resumed_without_duplicate_submit`。

### R-E01-01

过期草稿不能确认。主要入口为 `tests/test_media_jobs.py::test_expired_media_draft_cannot_confirm`。

### R-E01-02

任一成员过期整批拒绝。主要入口为 `tests/test_media_jobs.py::test_media_batch_confirm_rejects_entire_batch_when_one_draft_expired`。

### R-E01-03

重复确认只生成原批次。主要入口为 `tests/test_media_jobs.py::test_media_batch_confirm_is_atomic_and_idempotent`。

### R-E01-04

独立 PostgreSQL 验证来源撤销与派发序列化，草稿终态另测。主要入口为 `tests/test_media_handoff_postgres.py::test_source_cancellation_and_media_handoff_serialize`。

### R-E02-01

非公开或带签名的引用被拒绝。主要入口为 `tests/test_media_worker.py::test_provider_reference_rejects_internal_or_presigned_urls`。

### R-E02-02

创建回执丢失按原资产核对。主要入口为 `tests/test_media_reference_publisher.py::test_reference_publisher_recovers_lost_create_receipt_by_asset_name`。

### R-E02-03

重启后接着观察受限资产。主要入口为 `tests/test_media_reference_publisher.py::test_rate_limited_asset_poll_survives_worker_replacement`。

### R-E02-04

同摘要不同身份拒绝，原缓存未替换。主要入口为 `tests/test_media_reference_publisher.py::test_reference_asset_creation_is_atomic_for_parallel_provider_jobs`。

### R-E03-01

嵌套业务错误保留允许原因。主要入口为 `tests/test_receipt_faults.py::test_nested_image_error_preserves_safe_provider_reason`。

### R-E03-02

错误与成果并存或非 JSON 不发布。主要入口为 `tests/test_receipt_faults.py::test_image_error_cannot_publish_a_contradictory_url`。

### R-E03-03

不明提交只发一次 POST。主要入口为 `tests/test_receipt_faults.py::test_ambiguous_create_never_invites_recreation`。

### R-E03-04

按公开信封隐藏请求标识。主要入口为 `tests/test_media_worker.py::test_image_provider_failure_preserves_safe_http_and_business_code`。

### R-E04-01

空 200、错误类型和冲突响应进入未知。主要入口为 `tests/test_receipt_faults.py::test_ambiguous_create_never_invites_recreation`。

### R-E04-02

原任务查询失败不重建。主要入口为 `tests/test_media_worker.py::test_video_poll_service_unavailable_releases_existing_provider_job`。

### R-E04-03

已受理任务过期保留原身份，内容拒绝不重试。主要入口为 `tests/test_receipt_faults.py::test_ark_expired_after_acceptance_never_resubmits`。

### R-E04-04

不支持取消的任务按原执行收集迟到成果，通用任务等待外部结束。主要入口为 `tests/test_job_durability_review10.py::test_unsupported_cancel_is_soft_and_late_success_is_collected`。

### R-E05-01

模式与素材角色按冻结参数构造。主要入口为 `tests/test_media_worker.py::test_happywan_payload_preserves_modes_roles_and_parameter_ranges`。

### R-E05-02

断连不再提交，已有 ID 不丢失。主要入口为 `tests/test_media_worker.py::test_happywan_video_submit_transport_failure_is_unknown`。

### R-E05-03

损坏查询超过观察窗改待核对。主要入口为 `tests/test_media_worker.py::test_happywan_video_invalid_poll_past_window_becomes_unknown`。

### R-E05-04

错任务结果不下载。主要入口为 `tests/test_receipt_faults.py::test_poll_cannot_consume_foreign_receipt`。

### R-E06-01

布尔素材号不接受。主要入口为 `tests/test_pixverse_v7_provider.py::test_reference_upload_failure_cannot_start_generation`。

### R-E06-02

音视频限流不进入创单。主要入口为 `tests/test_pixverse_v7_provider.py::test_reference_upload_failure_cannot_start_generation`。

### R-E06-03

先成功后断开不采用半套引用。主要入口为 `tests/test_pixverse_v7_provider.py::test_second_reference_disconnect_preserves_no_partial_submission`。

### R-E06-04

本地准备失败无生成调用。主要入口为 `tests/test_pixverse_v7_provider.py::test_reference_upload_failure_cannot_start_generation`。

### R-E07-01

余额不足、权限和输入拒绝均只提交一次。主要入口为 `tests/test_pixverse_v7_provider.py::test_submission_reclaim_does_not_replay`。

### R-E07-02

含业务码的 503 不复位提交。主要入口为 `tests/test_pixverse_v7_provider.py::test_submission_reclaim_does_not_replay`。

### R-E07-03

空成功体不得算完成。主要入口为 `tests/test_pixverse_v7_provider.py::test_submission_reclaim_does_not_replay`。

### R-E07-04

提交限流有界，受理后不受提交上限影响。主要入口为 `tests/test_receipt_faults.py::test_exhausted_creation_limit_does_not_discard_accepted_poll`。

### R-E08-01

ID 缺失或不符不得发布。主要入口为 `tests/test_pixverse_v7_provider.py::test_mismatched_or_malformed_poll_is_never_published`。

### R-E08-02

错误状态类型不等同成功。主要入口为 `tests/test_pixverse_v7_provider.py::test_mismatched_or_malformed_poll_is_never_published`。

### R-E08-03

超窗保持未决，非法 URL 不交付。主要入口为 `tests/test_pixverse_v7_provider.py::test_expired_poll_or_unusable_result_is_not_published`。

### R-E08-04

取消不接受其他任务回执。主要入口为 `tests/test_pixverse_v7_provider.py::test_cancel_cannot_consume_another_video_receipt`。

### R-E09-01

损坏回执不激活音色。主要入口为 `tests/test_minimax_voice.py::test_broken_clone_receipt_does_not_activate_voice`。

### R-E09-02

原身份查询，错误库存不证明不存在。主要入口为 `tests/test_minimax_voice.py::test_uncertain_clone_reconciles_by_deterministic_voice_id`。

### R-E09-03

提交歧义和查询超时保留身份。主要入口为 `tests/test_media_worker.py::test_audio_submit_ambiguous_provider_failure_is_unknown`。

### R-E09-04

损坏、空包、零长度、无音轨及过大成员均拒绝。主要入口为 `tests/test_receipt_faults.py::test_unusable_audio_archives_never_publish`。

### R-E10-01

429 只对明确拒绝有限退避，带任务号不重复创单。主要入口为 `tests/test_receipt_faults.py::test_tripo_wait_budget_exhausted_on_explicit_limits`。

### R-E10-02

成功体缺任务号待核对。主要入口为 `tests/test_media_worker.py::test_tripo_success_without_task_id_is_unknown_not_rejected`。

### R-E10-03

过期和审核拒绝保留原任务号。主要入口为 `tests/test_receipt_faults.py::test_tripo_terminal_reason_preserves_original_identity`。

### R-E10-04

两个输出中第二个断连，只重取缺失项，第一次成果保留且不重新生成。主要入口为 `tests/test_receipt_faults.py::test_tripo_partial_download_reuses_first_role_and_never_regenerates`。

### R-E11-01

明确拒绝后不得采用其他任务。主要入口为 `tests/test_image_decompose_media.py::test_definitive_rejection_retries_without_adopting_other_task`。

### R-E11-02

独立 PostgreSQL 多仓库并发交接，原身份和代次防重复分层验证。主要入口为 `tests/test_media_handoff_postgres.py::test_concurrent_media_handoff_across_store_instances`。

### R-E11-03

旧原生句柄拒绝。主要入口为 `tests/test_image_decompose_media.py::test_legacy_native_handle_is_rejected_even_when_recorded`。

### R-E11-04

跨所有者及线程产物拒绝。主要入口为 `tests/test_image_decompose_media.py::test_handoff_rejects_artifact_from_another_owner_and_thread`。

### R-E12-01

下载超限中止并清暂存，另有断流和范围重试测试。主要入口为 `tests/test_media_durability_review11.py::test_provider_download_blocks_ssrf_redirects_and_streams_bounded`。

### R-E12-02

MIME 按文件签名校验，声明摘要不符时拒绝存储且原引用不可读。主要入口为 `tests/test_receipt_faults.py::test_declared_media_digest_cannot_publish_changed_source`。

### R-E12-03

对象写入拒绝及写成功丢确认后恢复，生成仅一次。主要入口为 `tests/test_media_durability_review11.py::test_sync_provider_receipt_survives_download_retry_without_resubmit`。

### R-E12-04

提交成功只重试收集。主要入口为 `tests/test_media_durability_review11.py::test_sync_provider_receipt_survives_download_retry_without_resubmit`。

### R-E13-01

续轮与详情错误字段相同。主要入口为 `tests/test_media_repository.py::test_direct_failure_continuation_matches_public_media_receipt`。

### R-E13-02

隔离四成员三成功一失败，全部终结才唤醒且成功成果仍可用。主要入口为 `tests/test_media_jobs.py::test_media_continuation_waits_for_every_image_and_video_job`。

### R-E13-03

迟到成功只重开一次。主要入口为 `tests/test_media_repository.py::test_late_success_reopens_batch_once_and_preserves_revision_on_retry`。

### R-E13-04

实际调度函数生成的 Broker 提交消息逐字段对照详情，覆盖普通及迟到续轮。主要入口为 `tests/test_media_repository.py::test_direct_media_submit_preserves_safe_receipt_and_late_revision`。

### R-E14-01

来源不可见与等待中不确认。主要入口为 `tests/test_media_repository.py::test_media_authority_delivers_source_terminal_outbox_only_after_core_terminal`。

### R-E14-02

只有权威终态允许 ACK。主要入口为 `tests/test_media_repository.py::test_media_authority_delivers_source_terminal_outbox_only_after_core_terminal`。

### R-E14-03

确认前失去租约，重新领取的出站 ID 与任务 ID 均相同。主要入口为 `tests/test_media_repository.py::test_media_completion_is_local_and_publishes_one_receipt`。

### R-E14-04

同一派发身份可重放。主要入口为 `tests/test_media_repository.py::test_core_media_authority_replays_one_dispatch_and_orders_cancel`。

### R-E15-01

未决任务按到期规则有限核对。主要入口为 `tests/test_media_repository.py::test_late_unknown_claim_is_due_bounded_disabled_and_fenced`。

### R-E15-02

迟到成功重开并保留修订号。主要入口为 `tests/test_media_repository.py::test_late_success_reopens_batch_once_and_preserves_revision_on_retry`。

### R-E15-03

待核对后终态拒绝保留原句柄且不再领取。主要入口为 `tests/test_media_repository.py::test_unknown_reconciles_definitive_failure_on_original_handle`。

### R-E15-04

迟到指令明确尊重后续输入、禁止重新生成，同修订号复用原键，取消另有测试。主要入口为 `tests/test_media_repository.py::test_direct_media_submit_preserves_safe_receipt_and_late_revision`。

### R-D08-01

收集 I/O 失败沿用原执行。主要入口为 `tests/test_job_worker.py::test_mime_io_failure_retries_collection_of_the_same_execution`。

### R-D08-02

确定性校验错误不重试。主要入口为 `tests/test_job_worker.py::test_deterministic_artifact_rejection_never_retries_collection`。

### R-D08-03

对象先提交后中断，重新绑定幂等且拒绝冲突，另有对象写确认丢失断言。主要入口为 `tests/test_job_artifacts.py::test_binding_is_idempotent_after_object_first_crash_and_conflicts_are_rejected`。

### R-D08-04

重启只再收集原执行。主要入口为 `tests/test_job_worker.py::test_collection_retry_survives_worker_restart_and_reuses_accepted_execution`。

### R-D09-01

未接受不调用提交。主要入口为 `tests/test_job_cancellation.py::test_cancel_before_acceptance_is_terminal_without_adapter_submit`。

### R-D09-02

停止失败不再应答成功，终态竞争幂等。主要入口为 `tests/test_job_api.py::test_stop_all_only_tolerates_a_terminal_race`。

### R-D09-03

不可取消媒体仍停止主轮，等外部完成。主要入口为 `tests/test_internal_tasks.py::test_cancel_task_with_uncancellable_media_still_stops_primary`。

### R-D09-04

旧代次不取消新工作。主要入口为 `tests/test_job_worker.py::test_stale_job_timeout_does_not_cancel_accepted_external_execution`。

### R-D10-01

一成功一失败整组只唤醒一次，所有成员身份和过滤原因均保留。主要入口为 `tests/test_job_continuation.py::test_mixed_group_keeps_success_and_sanitized_member_failure`。

### R-D10-02

崩溃后只恢复一条续轮。主要入口为 `tests/test_job_continuation.py::test_crash_after_turn_insert_replays_exactly_one_continuation`。

### R-D10-03

用户排队优先于自动续轮。主要入口为 `tests/test_job_continuation.py::test_user_turn_queued_before_completion_precedes_factual_continuation`。

### R-D10-04

以提交给 Broker 的真实续轮文本为边界，核对成员 ID、终态与安全原因，不推断模型决策。主要入口为 `tests/test_job_continuation.py::test_mixed_group_keeps_success_and_sanitized_member_failure`。

### R-B01-01

容量不足可重试且保留领取事实。主要入口为 `tests/test_allocation_dispatch.py::test_definitive_capacity_rejection_is_durable_and_retryable`。

### R-B01-02

未知创建有界等待且不重发。主要入口为 `tests/test_allocation_recovery.py::test_uncertain_creation_has_a_bounded_wait_without_reissuing`。

### R-B01-03

观测失败保留归属，空枚举不立即释放。主要入口为 `tests/test_allocation_dispatch.py::test_observation_failure_after_enqueue_preserves_allocation_ownership`。

### R-B01-04

调度者丢失不重建。主要入口为 `tests/test_allocation_dispatch.py::test_allocator_loss_keeps_unknown_and_never_reissues_create`。

### R-B02-01

等待方断开不取消已发起创建。主要入口为 `tests/test_allocation_dispatch.py::test_waiter_loss_does_not_cancel_provider_create_or_duplicate_on_recovery`。

### R-B02-02

重启后保留原意图。主要入口为 `tests/test_allocation_dispatch.py::test_allocator_loss_keeps_unknown_and_never_reissues_create`。

### R-B02-03

迟到结果只清原代次。主要入口为 `tests/test_allocation_dispatch.py::test_late_response_cleans_cancelled_waiter_and_original_reservation`。

### R-B02-04

不明结果保留清理义务和容量。主要入口为 `tests/test_sandbox_ownership.py::test_cleanup_worker_keeps_unknown_creation_pending_without_creating_again`。

### R-B03-01

元数据断开按原 ID 有限重试。主要入口为 `tests/test_sandbox_aliyun.py::test_info_disconnect_retries_same_id_once_and_preserves_failure`。

### R-B03-02

模板和句柄不匹配拒绝。主要入口为 `tests/test_sandbox_aliyun.py::test_aliyun_idempotency_rejects_different_template_with_same_compatibility_key`。

### R-B03-03

临时空列表不等于确认删除。主要入口为 `tests/test_sandbox_aliyun.py::test_aliyun_delete_does_not_trust_transient_inventory_absence`。

### R-B03-04

TTL、端点及续期阈值分别测试，不干预生产租约。主要入口为 `tests/test_harness_job.py::test_child_sandbox_renews_when_provider_ttl_crosses_configured_threshold`。

### R-B04-01

非就绪不阻塞主执行。主要入口为 `tests/test_persistent_workspace_primary.py::test_authenticated_old_user_turn_enqueues_ensure_without_waiting_for_provider`。

### R-B04-02

存储 RPC 结果未知后核对。主要入口为 `tests/test_persistent_workspace_service.py::test_generic_service_persists_provider_reconciliation_wait`。

### R-B04-03

旧扩容成功、失败、重试均不得覆盖删除；跨 RPC 检查点中断并保留清理身份。主要入口为 `tests/test_persistent_workspace_store.py::test_delete_during_expand_cannot_be_undone_by_late_receipt`。

### R-B04-04

旧领取不得推进或完成。主要入口为 `tests/test_persistent_workspace_store.py::test_stale_operation_claim_cannot_advance_or_complete`。

### R-B05-01

拒绝摘要不符和非法链接，启动签名校验单独覆盖。主要入口为 `tests/test_runtime_bundle.py::test_runtime_bundle_rejects_digest_mismatch_and_links`。

### R-B05-02

启动代理错误有限重试。主要入口为 `tests/test_runtime_client.py::test_runtime_configuration_retries_transient_proxy_startup_errors`。

### R-B05-03

子启动超时冲突使用同请求。主要入口为 `tests/test_runtime_client.py::test_runtime_configuration_retries_child_start_timeout_conflict`。

### R-B05-04

配置前必须有匹配的激活摘要，错误版本被拒绝。主要入口为 `tests/test_runtime_bundle.py::test_runtime_bundle_endpoint_requires_active_digest_before_configuration`。

### R-B06-01

内容变化不发布，恢复失败保留原版本。主要入口为 `tests/test_runtime_client.py::test_checkpoint_download_rejects_changed_snapshot_bytes_without_publishing`。

### R-B06-02

分片冲突及摘要拒绝，断连按完整对象重试。主要入口为 `tests/test_project_uploads.py::test_chunk_conflict_commit_digest_and_replayed_old_receipt`。

### R-B06-03

无效快照回退且不自动启动。主要入口为 `tests/test_broker.py::test_invalid_checkpoint_rolls_back_without_starting_harness`。

### R-B06-04

原最后可用指针不被失败覆盖。主要入口为 `tests/test_broker.py::test_restore_failure_never_replaces_last_good_checkpoint`。

### R-B07-01

非托管路径与大文件有界入口。主要入口为 `tests/test_project_uploads.py::test_chunked_upload_rejects_unmanaged_paths`。

### R-B07-02

分片和提交丢回执仍只提交正确内容。主要入口为 `tests/test_project_uploads.py::test_large_attachment_crosses_bounded_ingress_with_exact_commit`。

### R-B07-03

启动前传输耗尽有稳定错误。主要入口为 `tests/test_broker.py::test_attachment_transport_failure_is_stable_and_pre_execution`。

### R-B07-04

进度按字节有界且最终内容校验。主要入口为 `tests/test_broker.py::test_attachment_materialization_projects_bounded_byte_progress`。

### R-B08-01

无效下载不进入可读缓存。主要入口为 `tests/test_projectfs.py::test_invalid_download_never_enters_cache`。

### R-B08-02

单对象并发共用读取，短读、空读与等长损坏均不得发布。主要入口为 `tests/test_projectfs.py::test_invalid_download_never_enters_cache`。

### R-B08-03

发布有序、幂等、显式确认。主要入口为 `tests/test_projectfs_publish.py::test_multiple_publishes_are_ordered_idempotent_and_acknowledged`。

### R-B08-04

重新打开存储后只有精确确认的版本可以清理。主要入口为 `tests/test_projectfs_publish.py::test_multiple_publishes_are_ordered_idempotent_and_acknowledged`。

### R-B09-01

越权及运行中接管被拒绝。主要入口为 `tests/test_sandbox_inspector.py::test_sandbox_control_is_owner_scoped_and_blocks_active_turn`。

### R-B09-02

预览就绪探测失败停止服务，非成功根文档拒绝。主要入口为 `tests/test_preview_cli.py::test_preview_cli_stops_service_when_readiness_fails`。

### R-B09-03

断开后输入和窗口尺寸可恢复。主要入口为 `tests/test_runtime_terminal.py::test_runtime_pty_supports_input_replay_resize_and_delete`。

### R-B09-04

过期控制与复用沙箱授权拒绝。主要入口为 `tests/test_sandbox_inspector.py::test_port_grant_rejects_reused_sandbox_and_revokes_grant`。

### R-C01-01

本地预算拒绝在上游调用前记录。主要入口为 `tests/test_gateway_security.py::test_local_budget_rejection_terminalizes_model_activity_before_upstream`。

### R-C01-02

稳定拒绝和临时失败分开。主要入口为 `tests/test_model_health.py::test_hard_rejection_is_not_cleared_by_timeout_or_single_success`。

### R-C01-03

断流不结算不完整用量。主要入口为 `tests/test_gateway_security.py::test_interrupted_stream_never_settles_an_initial_partial_usage`。

### R-C01-04

连续健康观测后恢复。主要入口为 `tests/test_model_health.py::test_transient_failures_and_recovery_require_consecutive_observations`。

### R-C02-01

缺启动文件时无执行记录，命令未接收输入。主要入口为 `tests/test_runtime_boundaries.py::test_missing_runner_executable_never_registers_an_execution`。

### R-C02-02

后续恢复失败不丢已接受输入。主要入口为 `tests/test_codex_runner.py::test_codex_runner_reports_accepted_input_when_post_turn_resume_fails`。

### R-C02-03

真实子进程输出失败工具帧并非零退出，终态失败，保留工具身份。主要入口为 `tests/test_runtime_boundaries.py::test_partial_protocol_exit_keeps_failure_and_filters_internal_frames`。

### R-C02-04

无终帧不能判成功，流重连不重复 POST。主要入口为 `tests/test_runtime_boundaries.py::test_stream_eof_without_result_is_failure`。

### R-C03-01

模型拒绝与跨协议入口分别在模拟上游、网关策略验证。主要入口为 `tests/test_gateway_security.py::test_native_model_endpoint_policy_rejects_cross_protocol_and_unneeded_routes`。

### R-C03-02

协议错误终帧保持失败。主要入口为 `tests/test_adapters.py::test_terminal_protocol_events_preserve_failure_instead_of_claiming_success`。

### R-C03-03

合成 Claude 协议先发部分公开文本，再非零退出，保留片段但明确失败。主要入口为 `tests/test_runtime_boundaries.py::test_partial_protocol_exit_keeps_failure_and_filters_internal_frames`。

### R-C03-04

非公开帧不进事件，另验 Runtime 重启时事件日志恢复。主要入口为 `tests/test_runtime_boundaries.py::test_partial_protocol_exit_keeps_failure_and_filters_internal_frames`。

### R-C04-01

真实协议形状的预算拒绝先于调用，未请求真实模型。主要入口为 `tests/test_gateway_security.py::test_native_model_protocols_enforce_output_budget`。

### R-C04-02

失败终帧先于退出。主要入口为 `tests/test_deepseek_runner.py::test_deepseek_runner_emits_explicit_failed_completion_before_exit`。

### R-C04-03

恢复时再次注入安全指令。主要入口为 `tests/test_deepseek_runner.py::test_deepseek_resumed_session_reinjects_compact_security_instructions`。

### R-C04-04

快照和工具身份稳定去重。主要入口为 `tests/test_adapters.py::test_deepseek_assistant_messages_stream_and_repeated_snapshots_are_deduplicated`。

### R-C05-01

参数定位不回显输入。主要入口为 `tests/test_gateway.py::test_gateway_media_validation_reports_field_path_without_echoing_input`。

### R-C05-02

真实子进程超时后终止，另有 CLI 非零退出前端失败卡片回归。主要入口为 `tests/test_runtime_boundaries.py::test_background_deadline_kills_process_ignoring_sigterm_and_reports_timed_out`。

### R-C05-03

工具输出超过 64 KiB 且含敏感标记，页面只渲染有界诊断，另见 web/src/ToolFailure.test.jsx。主要入口为 `tests/browser_tool_failure.cjs`。

### R-C05-04

网关对技能不兼容与子任务网络拒绝返回稳定码，ToolFailure 与浏览器按相同码提示，未断言模型后续自主选择。主要入口为 `tests/test_gateway.py::test_parent_catalog_guides_incompatible_child_skills`。

### R-C06-01

完整损坏拒绝、半截尾部可修复。主要入口为 `tests/test_runtime_event_journal.py::test_execution_journal_fails_closed_on_a_complete_corrupt_record`。

### R-C06-02

持久化失败不 ACK。主要入口为 `tests/test_runtime_stream_buffer.py::test_runtime_stream_buffer_never_acknowledges_failed_persistence`。

### R-C06-03

跳号、损坏行、布尔序号及终态缺口均从最后连续序号重连，重复帧丢弃。主要入口为 `tests/test_runtime_client.py::test_stream_gap_requires_replay_from_last_contiguous_event`。

### R-C06-04

轮次状态事件阻止旧快照回退。主要入口为 `tests/browser_turn_state_sse.cjs`。

### R-D04-01

业务信息缺失为阻塞。主要入口为 `tests/test_harness_job.py::test_child_missing_business_fact_returns_blocked_not_failed`。

### R-D04-02

缺沙箱终止而非无限等待。主要入口为 `tests/test_harness_job.py::test_missing_child_sandbox_is_terminal_not_an_infinite_pending_status`。

### R-D04-03

已受理后采用唯一原运行实例。主要入口为 `tests/test_harness_job.py::test_child_submission_recovery_adopts_unique_runtime_execution`。

### R-D04-04

Child 失败通过实际父轮调度函数，保留子任务 ID、原因和排查编号，过滤敏感标记。主要入口为 `tests/test_job_continuation.py::test_child_failure_reaches_parent_with_safe_diagnostic_identity`。

### R-D05-01

摘要变化或缺校验拒绝。主要入口为 `tests/test_reviewer_workflow_review15.py::test_review_rejects_missing_validation_and_changed_digest`。

### R-D05-02

格式异常的裁决与门禁一起终结。主要入口为 `tests/test_reviewer_workflow_review15.py::test_malformed_verdict_terminalizes_job_and_gate_atomically_without_worker_escape`。

### R-D05-03

强制审核与可选审核分流。主要入口为 `tests/test_reviewer_workflow_review15.py::test_revise_and_required_failure_retain_candidates_while_optional_failure_publishes`。

### R-D05-04

晚到强制门禁不能修改已决结果。主要入口为 `tests/test_reviewer_workflow_review15.py::test_late_required_gate_rejected_but_mixed_advisory_review_allowed`。

### R-D06-01

缺音轨属于输入失败。主要入口为 `tests/test_controlled_media_adapter.py::test_transcribe_exposes_missing_audio_as_non_infrastructure_input_failure`。

### R-D06-02

CUDA 环境错误映射节点健康重试。主要入口为 `tests/test_controlled_media_adapter.py::test_segment_exposes_controlled_cuda_failure_as_node_health_retry`。

### R-D06-03

受控执行取消等待线程退出，后台进程超时走终止流程。主要入口为 `tests/test_controlled_media_adapter.py::test_default_controlled_runner_joins_its_thread_before_cancellation_returns`。

### R-D06-04

输出集合按数量、次序和总量拒绝，不发布不合规集合。主要入口为 `tests/test_job_artifacts.py::test_collection_rejects_cardinality_order_and_aggregate_limits`。

### R-D07-01

调度接口鉴权容量与生命周期。主要入口为 `tests/test_gpu_scheduler.py::test_gpu_scheduler_http_client_auth_capacity_and_lifecycle`。

### R-D07-02

模拟过期节点失联不再分配，不触碰物理设备。主要入口为 `tests/test_gpu_scheduler.py::test_simulated_node_loss_and_stale_generation_do_not_free_busy_uuid`。

### R-D07-03

未确认进程消失前不复用。主要入口为 `tests/test_gpu_scheduler.py::test_expired_gpu_lease_waits_for_process_absence_before_reuse`。

### R-D07-04

模拟设备 UUID 仍在租约时，错误代次释放失败，后续不能重复分配。主要入口为 `tests/test_gpu_scheduler.py::test_simulated_node_loss_and_stale_generation_do_not_free_busy_uuid`。

### R-G01-01

过期签名 401、跨所有者访问隔离分别断言。主要入口为 `tests/test_internal_tasks.py::test_signed_tasks_are_idempotent_isolated_and_polled`。

### R-G01-02

Chromium 注入 202 与同代次就绪，真实代理 304 后正确读到结果。主要入口为 `tests/browser_task_result_recovery.cjs`。

### R-G01-03

旧投影不会覆盖新代次。主要入口为 `tests/test_internal_tasks.py::test_task_projection_dirty_generation_fences_stale_completion`。

### R-G01-04

同一代次 202 转终态、结果断连恢复和切换任务已验证，另有真实 202、304、成功与结果读取。主要入口为 `tests/browser_task_result_recovery.cjs`。

### R-G02-01

建连失败才切换。主要入口为 `tests/test_task_client.py::test_task_client_fails_over_only_connect_failure_to_api_peer`。

### R-G02-02

真实代理处理模拟上游读断开，不切换副本；损坏响应体关闭流并保留请求号。主要入口为 `tests/test_task_client.py::test_response_loss_after_post_is_not_a_connect_retry`。

### R-G02-03

代理保留等待秒数和上游编号。主要入口为 `tests/test_task_client.py::test_admission_rejection_keeps_wait_and_request_id_without_resubmitting`。

### R-G02-04

HTML 网关响应隐藏原文并保留排查号，浏览器恢复另测。主要入口为 `tests/browser_recovery_autoclear.cjs`。

### R-G03-01

同一个 Job 对照公开投影和执行图排查号。主要入口为 `tests/test_execution_graph.py::test_execution_graph_connects_job_group_to_internal_continuation_and_sanitizes_errors`。

### R-G03-02

媒体被拒且有原任务号，图与详情均为 accepted 并保留相同编号。主要入口为 `tests/test_execution_graph.py::test_execution_graph_projects_media_jobs_and_connects_media_continuation`。

### R-G03-03

分页和历史扩展正常。主要入口为 `tests/test_execution_graph.py::test_execution_graph_default_window_and_historical_expansion`。

### R-G03-04

桌面移动视口执行图均验证。主要入口为 `tests/browser_execution_graph.cjs`。

### R-G04-01

嵌套诊断和敏感格式负测。主要入口为 `tests/test_public_error_projection.py::test_public_projection_removes_nested_diagnostics_and_keeps_one_job_identity`。

### R-G04-02

非法历史值不阻止读取。主要入口为 `tests/test_public_error_projection.py::test_malformed_historical_failure_keeps_projection_available`。

### R-G04-03

500 字节限制不截断有效字符，公开原因再次验证。主要入口为 `tests/test_public_error_projection.py::test_multibyte_limit_revalidates_complete_public_characters_only`。

### R-G04-04

日志固定结构负测与续轮消息安全原因独立检查。主要入口为 `tests/test_observability.py::test_runtime_console_json_handler_emits_safe_fixed_schema`。

### R-G05-01

静默连接有数据库回退。主要入口为 `tests/test_event_bus_boundaries.py::test_redis_connected_but_silent_has_bounded_database_fallback`。

### R-G05-02

日志重放和游标恢复。主要入口为 `tests/test_runtime_event_journal.py::test_execution_journal_reloads_unacknowledged_events_and_compacts_segments`。

### R-G05-03

旧模型进度不会覆盖终态。主要入口为 `tests/test_execution_graph.py::test_terminal_parent_closes_stale_model_progress_in_projection`。

### R-G05-04

任务切换后旧结果和删除迟到均不覆盖新选择；另有聊天导航与增量回放回归。主要入口为 `tests/browser_thread_navigation.cjs`。

### R-G06-01

旧表识别和完整迁移通过。主要入口为 `tests/test_turn_admission.py::test_admission_migration_preserves_existing_conversations`。

### R-G06-02

缺失约束名只进异常注释，公开码不变。主要入口为 `tests/test_domain_database.py::test_missing_constraint_is_named_without_exposing_schema_body`。

### R-G06-03

补列后故意失败，列和摘要均回滚。主要入口为 `tests/test_turn_admission.py::test_migration_fault_rolls_back_all_added_columns_and_digest`。

### R-G06-04

重复迁移保持原会话。主要入口为 `tests/test_turn_admission.py::test_admission_migration_preserves_existing_conversations`。

### R-H01-01

路径与伪造异常码不外露。主要入口为 `tests/test_site_durability_review12.py::test_site_validation_failure_never_publishes_exception_text`。

### R-H01-02

暂存拒绝终止并提示权限。主要入口为 `tests/test_site_durability_review12.py::test_staging_permission_failure_is_terminal_without_retry`。

### R-H01-03

激活失败重试不新增版本。主要入口为 `tests/test_site_durability_review12.py::test_activation_failure_retries_without_duplicate_version`。

### R-H01-04

旧版本重新激活、站点读取和下线均有断言。主要入口为 `tests/test_site_deployment.py::test_site_job_is_durable_versioned_and_recoverable`。

### R-H02-01

错误格式不尝试转换。主要入口为 `tests/test_document_preview.py::test_presentation_preview_rejects_other_formats`。

### R-H02-02

超时不留半份缓存，原件不动。主要入口为 `tests/test_document_preview.py::test_preview_timeout_does_not_cache_partial_pdf_or_remove_original`。

### R-H02-03

损坏 PDF 缓存丢弃并重新生成。主要入口为 `tests/test_document_preview.py::test_damaged_preview_rebuilds_without_returning_cached_garbage`。

### R-H02-04

关闭下载迭代器模拟断连，重新读取原件并比对摘要，另有页面降级测试。主要入口为 `tests/test_document_preview.py::test_interrupted_preview_download_keeps_immutable_source_available`。

### R-H03-01

目标副作用和回执同事务回滚。主要入口为 `tests/test_domain_handoff.py::test_target_failure_rolls_back_effect_and_receipt`。

### R-H03-02

丢回复和重启不重复提交。主要入口为 `tests/test_domain_handoff.py::test_lost_reply_and_process_restart_deduplicate_committed_effect`。

### R-H03-03

冲突重试和错误目标拒绝。主要入口为 `tests/test_domain_handoff.py::test_conflicting_retry_and_wrong_target_are_rejected`。

### R-H03-04

单流失败不阻塞其他队列。主要入口为 `tests/test_domain_handoff.py::test_failed_stream_does_not_block_other_work`。

### R-H04-01

主失败和清理失败各有编号。主要入口为 `tests/test_public_error_projection.py::test_cleanup_failure_does_not_replace_primary_job_failure`。

### R-H04-02

外部工作停止和容量释放分段恢复，不提前释放，另有撤销失败保持所有权测试。主要入口为 `tests/test_job_durability_review10.py::test_cleanup_phase_recovery_after_external_quiescence_and_capacity_release`。

### R-H04-03

清理失败可跨重启重试。主要入口为 `tests/test_job_durability_review10.py::test_cleanup_failure_is_durable_and_retried_after_worker_restart`。

### R-H04-04

确认不存在与释放容量受代次保护。主要入口为 `tests/test_sandbox_ownership.py::test_cleanup_claim_fences_absence_and_separate_capacity_release`。
