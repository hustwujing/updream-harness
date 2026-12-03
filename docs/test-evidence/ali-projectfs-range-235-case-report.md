# Ali Parallel ProjectFS Hydration 235-Case Report

## Result

- Scope: `composite_verified`
- Catalog: 235 runnable real cases
- Success: 235
- Program failure: 0
- Non-program failure: 0
- Unrun: 0
- Mean completed duration: 292.697 seconds
- Machine report: `.data/evidence/real-campaign/all-real-235-projectfs-resume1-db61157.json`
- Runtime Code Bundle: `5387dfd4fa60c6793fdb1271e91bdf0e3919534e32717c2ecb728eb2c4eeb739`

The prior 234 successes retain their tested revisions. This change reran only
PF03, PF04, PF06, PF07, PF08 and QW01 plus new PF09. A first PF09 attempt proved
four successful Range responses and exact file delivery but exposed a Runtime
progress callback closure defect; file I/O remained successful while the
content-free progress path failed. Commit `db61157` adds the failing component
regression and fixes the callback. PF06 and PF09 then passed.

## Parallel Range And SSE Evidence

- PF09 uploaded one unique 32 MiB Project File.
- Runtime split it into four 8 MiB ranges with configured concurrency four.
- The four real Gateway 206 responses overlapped. Individual response durations
  were 141, 155, 196 and 266 ms; observed parallel wall time was about 398 ms.
- Runtime journal retained one stable Project File activity with started,
  three monotonic progress samples and finished.
- Complete size and SHA-256 were verified before atomic cache publication.
- PF06 reverified first-open hydration, checkout overlay, ordered publication
  and next-Turn latest-version reads.
- PF08 SIGKILLed PlatformWorker and reverified exactly-once publication after
  takeover.
- QW01 reverified real model routing through the released Gateway.
- The selected Ali idle same-Thread Sandbox keepalive is 120 seconds. Active
  execution renewal and provider TTL are unchanged.

## Verification

- Focused Runtime/Gateway/Broker/Bundle gate: 274 passed.
- ProjectFS component and projection regression after the callback fix: 17 passed.
- Frontend: 55 passed; production build passed.
- Final full Python gate after the callback fix: 1833 passed, 23 skipped,
  0 failed in 390.53 seconds.
- API health: ok; Ali backend active; database healthy; PlatformWorker leader
  generation 105 active; observability drops/schema/export/disk errors all zero.
- API release: `a819b2bf6d04eef33f7d5d0fb45fa27c11545831bc7649661450c57425b50323`.
- PlatformWorker release: `758e0003fd9b9458a7dbad24a72383c0dd89dc31807e240c445470a6291db562`.
- Sandbox Gateway release: `0ee0de63bc9b4a2eab1f9b6f9b73859c4612611660896cfb8a4a9f35eb28d239`.
- JobWorker release: `335693de5882a3bdff38677e57123fcc9a40102d54ea2cec9e7f744886aa632f`.
- AllocationWorker release: `3df0a5ad84a04d70b0e9777a3a03b2557414d6bb329de0d7482c90b2a705bd36`.
- ControlledWorker release: `d915d6f98ab80f958fb232c28ad4e84c4eb3b63392c9c49faf5c987d3f38831d`.
- MediaWorker release: `bfd241013e67bc925e0076f497b8a33896f4f7e7acb69b7b1e97812658f5d111`.
- SiteWorker release: `fe4cbe3c743ec167c2fd0265579a866c8f23738d9795957ced68f1a334b11317`.
- GPU Scheduler release: `7e7c7cd80dfe6d35f92bf2d1a469d8fbc9d770b781c22bb89e14b7126c333d42`.

## Post-Baseline Activity And Sandbox Expiry Verification

The catalog result above remains a composite 235/235 result. Two shared
lifecycle fixes made after that campaign were verified with affected cases
instead of repeating unrelated Provider and media cases:

- PF09 passed again at `cd7675d` and requires one activity identity to finish as
  one completed execution-graph step. This locks the fix that merges
  started/progress/finished Runtime events instead of leaving earlier progress
  Items spinning until Turn termination. Evidence:
  `.data/evidence/real-campaign/PF09-activity-close-cd7675d.json`.
- P18 passed again at `08d5029` in 15.932 seconds. It restored its checkpoint,
  released the second takeover explicitly and cleaned its test Thread `1/1`.
  Evidence: `.data/evidence/real-campaign/P18-ttl-release-08d5029.json`.
- Sandbox startup now validates Provider TTL, renewal interval, renewal
  threshold, cleanup safety, retained-session keepalive, user-control TTL,
  port-grant TTL and terminal-ticket ordering for fake, Ali and OpenSandbox.
  Turn, Job and Allocation lease/recovery ordering is validated in the same
  startup gate. Worker lease heartbeats whose intervals are derived as one
  third of their lease do not expose a second independently configurable TTL.
- The release was exercised with SIGKILL. PlatformWorker advanced from leader
  generation 106 to 107. Its first cleanup scan converged all ten historical
  expired P18 controls: `sandbox_controls=0`, all 949 ownership rows are
  `RELEASED`, and every released row has provider absence and capacity release
  confirmed. The replacement process recorded zero
  `sandbox.control.expiry_failed` and zero expiry-scan failures.
- Final Python gate after both lifecycle fixes: 1838 passed, 23 skipped,
  0 failed in 408.61 seconds. Frontend code was unaffected; the retained
  frontend evidence remains 55 passed plus a successful production build.
- Current API release:
  `394b023bc755939cedf3d45f3a90e740c7d6c2437951b1c08e0269915b237784`.
- Current PlatformWorker release:
  `e54c58c3c70fbc829b0c7759030a87e9431b1449504be4f907ee7bbd8534127c`.
- Current Sandbox Gateway release:
  `9ded545e9d70f45b44daebaae8f807aa452ada0723442fa4565464b28c9f593e`.
- Current JobWorker release:
  `62898f9318f7aca952946349e00da25162b7e9ac35313aa0bc123ea866a1f076`.
- Current AllocationWorker release:
  `538975f4485431d7bfc9504884be20246f11288d3090447bc81f37968d9ac989`.
- Current ControlledWorker release:
  `dd1fae61f8d7a7672dade54faa622549f77b7ad3d37c179abff50a1b408d89d2`.
- Current MediaWorker release:
  `20666b1d2ce1ba4705c1872c7c721808e31c38fed79710d9eb8b65ca8ac8f5fe`.
- Current SiteWorker release:
  `40b7d73134d35ff26dd4429aaa20e7a7ec9b4ad73def709343d059304c6ed225`.

GPU Scheduler and image-inference were unaffected and retained their selected
releases.

## Infrastructure Convergence Follow-Up

Revision `6673b8e` closes three post-campaign infrastructure leaks without
changing the retained 235/235 catalog result:

- A dispatched UNKNOWN Sandbox allocation now becomes ABSENT only after its
  frozen provisioning TTL plus Provider safety window and a successful empty
  inventory observation. Provider observation failure remains UNKNOWN.
- Persistent-workspace operations are single-flight per binding; deletion
  supersedes older provision work and a late completion cannot reactivate a
  deleted binding.
- JobWorker now consumes delegated Media terminal outbox rows only after the
  matching Core Job is terminal. Direct Media remains acknowledged by its
  sealed-batch continuation.

Deployment and real evidence:

- The historical allocation reached ABSENT after 9217 observations; its cleanup
  then completed on attempt 933 and released the last retained scheduler
  reservation. Final counts are 436 completed cleanups, 359 released resource
  reservations and zero pending cleanup.
- Both deleted provision operations converged to COMPLETED/OBSOLETE.
- All 50 pending delegated Media outbox rows converged; all current rows are
  delivered (197 at initial convergence and 198 after XDB02).
- XDB02 passed in 90.919 seconds after a real JobWorker SIGKILL, preserving the
  same Provider execution and collecting two outputs. Evidence:
  `.data/evidence/real-campaign/XDB02-infra-convergence-b91cffc.json`.
- AFS12 passed in 42.413 seconds and deleted the real Ali Volume, Access Point
  and AgenticSpace in reverse order. Evidence:
  `.data/evidence/real-campaign/AFS12-infra-convergence-6673b8e.json`.
- AP02 passed from a clean worktree in 3.317 seconds: the real Ali create
  response was dropped and reconciled through the original allocation identity.
  Evidence:
  `.data/evidence/sandbox-provider/AP02-infra-convergence-clean-6673b8e.json`.
- Focused shared-contract gate: 94 passed, 5 skipped; the post-fix allocation
  gate also passed. The clean detached full Python run passed 1840 tests with 24
  skipped and only the intentionally absent ignored `web/dist` check failing;
  after materializing the exact selected frontend build, that final check
  passed. This yields 1841 passed and zero code failures for the revision.

Selected releases are API `9ab05d9698719af7bba29295bf67ec0e0b6d32db0393c7c09462b23766649efa`,
PlatformWorker `0402cd0f24bd9eb9ce0deffd89f304b443a2ec41e768f0634ccd943a61875f8a`,
Sandbox Gateway `08a1944df096c436b0bc8c1d335ad1555689a65bf4c067e10c864666590894c7`,
JobWorker `5f9c3bfabfa01e3d901dffc1fbc589a8ad9bebae7aeaf6566e809d998efac205`,
AllocationWorker `7ff0340878bcb1b7efc864d0de98e832aa51697d16604946988f26c811ac8bfd`,
ControlledWorker `204ff3fbbe3379dab435ccfa50dc72718f26f18813481a7e3f2c6572708138ff`
and MediaWorker `bb6f347f840e5cd7378cbe9ad04dab165e8f2ff3af543af83304fa7315f3dc72`.

## Model Health And Global ProjectFS Follow-Up

Revision `9729ee1` adds two post-campaign hardenings:

- Model health maps the Provider's stable
  `model_protocol_not_supported` response to
  `unavailable/model_route_missing`. Confirmed unavailable routes use the
  configurable `model_probe_unavailable_retry_seconds` interval (3600 seconds
  in the Ali deployment), while 429, 5xx and transport failures remain
  selectable transient evidence.
- ProjectFS now shares one fixed-size Range executor across every concurrently
  opened file in a Runtime. The configured concurrency is global rather than
  multiplied per file. Completed progress publisher tasks are removed and
  pending publishers drain before manifest replacement. Cache-hit SHA-256
  verification remains because Harness and Runtime share an OS UID.

Verification:

- Clean detached Python gate: 1844 passed, 24 skipped, 0 failed in 439.55
  seconds.
- Model/catalog/config focused gate: 70 passed.
- ProjectFS/Runtime focused gate: 22 passed.
- PF09 passed in 16.514 seconds with one 32 MiB file, four 8 MiB ranges,
  concurrency four, three monotonic progress samples, exact digest, one
  completed step and successful cleanup. Evidence:
  `.data/evidence/real-campaign/PF09-global-projectfs-9729ee1.json`.
- Runtime telemetry for that Turn reports
  `service.version=a9eb33ffb2dfc7ce5391522ba3fad2eca6f00568e9bd09459a4fb5187b59ecbb`,
  exactly matching the selected signed 79-file Runtime Code Bundle.
- Live catalog evidence marks `deepseek-r1` unavailable with
  `model_route_missing`, while `deepseek-v4.1-flash` remains available.
- On the next deployed five-minute refresh, model-provider requests fell from
  42 to 32 and HTTP 400 responses fell from nine to zero. The unavailable
  model's `checked_at` remained unchanged, while available and transient-502
  routes continued probing.

Selected Host releases are API
`633bc105ee7593689b9084cb5427a7f600299a8e111ff47442514c3634b0d2e3`,
PlatformWorker
`59387033c3b5207dfc3ece280cbd8c91e24315f0c6d0975a9a209ad8e2d9dd2c`,
Sandbox Gateway
`465dd2e35e6e74c4d7c97c37922c27adfb6c4fbe619b88b1d2fbc773697ae7a3`,
JobWorker
`2ddc4d4816ec0fd586086e477dfc36808259d87f6763a582d67ddeec0591fc03`,
AllocationWorker
`8661a34d2654302229b443428e116913a93d194a701679aa7c88dd6d0dbcc6fb`,
ControlledWorker
`3e767a954aab856c7caaa1e4c3e786dae691e253a69380b29224763548c4ef10`,
MediaWorker
`bd3282e75bb1d652b067c5a95ad52b7b345cea8780eb348d91f320313a688251`
and SiteWorker
`ac957ce1a6fdf1d10ea1a39e1a115c00bb1132d01bf39bbc774a96f8abf24a8a`.

## Per-Case Results

| Case | Title | Result | Tested revision | Seconds |
| --- | --- | --- | --- | --- |
| `S01` | 图片中心裁切 | Success | `4c05dd1` | 38.314 |
| `S02` | 图片等比缩小 | Success | `4c05dd1` | 35.259 |
| `S03` | 图片顺时针旋转 | Success | `4c05dd1` | 53.428 |
| `S04` | 图片水平镜像 | Success | `4c05dd1` | 52.415 |
| `S05` | 图片亮度调整 | Success | `4c05dd1` | 52.579 |
| `S06` | 图片灰度化 | Success | `4c05dd1` | 44.564 |
| `S07` | 图片高斯模糊 | Success | `4c05dd1` | 44.565 |
| `S08` | 图标抠透明背景 | Success | `4c05dd1` | 69.779 |
| `S09` | SAM3人像分割 | Success | `4c05dd1` | 451.108 |
| `S10` | 图片文字识别 | Success | `4c05dd1` | 107.161 |
| `S11` | PNG转JPEG | Success | `4c05dd1` | 34.697 |
| `S12` | WebP缩略图 | Success | `4c05dd1` | 47.943 |
| `S13` | 音频精确截取 | Success | `4c05dd1` | 56.109 |
| `S14` | 音量降低6dB | Success | `4c05dd1` | 55.3 |
| `S15` | 音频首尾渐变 | Success | `4c05dd1` | 69.399 |
| `S16` | 视频提取音频 | Success | `4c05dd1` | 51.988 |
| `S17` | 视频精确剪切 | Success | `4c05dd1` | 59.139 |
| `S18` | 视频等比缩小 | Success | `4c05dd1` | 38.711 |
| `S19` | 视频顺时针旋转 | Success | `4c05dd1` | 44.815 |
| `S20` | 两倍速保音高 | Success | `4c05dd1` | 58.187 |
| `S21` | 移除视频音轨 | Success | `4c05dd1` | 45.98 |
| `S22` | 按时刻抽帧 | Success | `4c05dd1` | 60.213 |
| `S23` | 视频帧率转换 | Success | `4c05dd1` | 46.893 |
| `S24` | 视频黑白效果 | Success | `4c05dd1` | 79.22 |
| `S25` | 右上角透明图标 | Success | `469fd2d` | 65.08 |
| `S26` | 真实语音转写 | Success | `469fd2d` | 277.401 |
| `S27` | 真实文生图 | Success | `469fd2d` | 303.133 |
| `S28` | 真实文生视频 | Success | `469fd2d` | 764.536 |
| `S29` | 真实图生视频 | Success | `469fd2d` | 563.084 |
| `S30` | 字幕整理为文字 | Success | `469fd2d` | 278.018 |
| `S31` | 保留静音音轨 | Success | `469fd2d` | 253.199 |
| `C01` | 三段精剪与配乐 | Success | `469fd2d` | 400.95 |
| `C02` | 双片段交叉淡化 | Success | `469fd2d` | 324.041 |
| `C03` | 竖屏字幕与角标 | Success | `469fd2d` | 208.327 |
| `C04` | 抠图后视频合成 | Success | `469fd2d` | 276.746 |
| `C05` | 人像分割精修海报 | Success | `89599ce` | 455.04 |
| `C06` | 跨图调色批量输出 | Success | `469fd2d` | 568.873 |
| `C07` | OCR驱动文字替换 | Success | `469fd2d` | 318.24 |
| `C08` | 透视校正打印卡片 | Success | `469fd2d` | 208.615 |
| `C09` | 真实图片分层与ORA | Success | `469fd2d` | 244.411 |
| `C10` | 异构素材竖版混剪 | Success | `469fd2d` | 176.346 |
| `C11` | 四宫格视频 | Success | `469fd2d` | 178.721 |
| `C12` | 图片动态幻灯片 | Success | `469fd2d` | 178.262 |
| `C13` | 分段变速与定格 | Success | `469fd2d` | 182.107 |
| `C14` | 倒放混剪 | Success | `89599ce` | 144.275 |
| `C15` | 旁白配乐压低与字幕 | Success | `89599ce` | 166.862 |
| `C16` | 降噪与双格式播客 | Success | `89599ce` | 339.23 |
| `C17` | 中英字幕品牌短片 | Success | `89599ce` | 204.73 |
| `C18` | 音画分离后重组 | Success | `89599ce` | 148.287 |
| `C19` | 海报动画与透明角标 | Success | `89599ce` | 155.193 |
| `C20` | 精修人像双背景对照 | Success | `89599ce` | 292.327 |
| `C21` | 并行预处理后汇合 | Success | `89599ce` | 194.929 |
| `C22` | 24片段长程批处理与暂停续跑 | Success | `89599ce` | 735.727 |
| `C23` | 局部模糊遮挡与合成 | Success | `89599ce` | 147.639 |
| `C24` | 静音替换配乐与封面 | Success | `89599ce` | 153.898 |
| `C25` | 多画幅并行交付 | Success | `89599ce` | 173.359 |
| `C26` | OCR定位后真实AI消除 | Success | `89599ce` | 393.196 |
| `C27` | 文生图再编辑品牌海报 | Success | `89599ce` | 293.556 |
| `C28` | 文生视频竖版包装 | Success | `89599ce` | 385.581 |
| `C29` | 1080p长片与节点接管 | Success | `89599ce` | 349.151 |
| `C30` | 女孩图片到15秒海滩跑步完整视频 | Success | `89599ce` | 449.605 |
| `R01` | 待确认时改交付名称 | Success | `89599ce` | 1110.004 |
| `R02` | 待确认时改尺寸与格式 | Success | `89599ce` | 393.206 |
| `R03` | 待确认时改素材选择与顺序 | Success | `89599ce` | 325.697 |
| `R04` | 部分完成时追加输出格式 | Success | `89599ce` | 627.688 |
| `R05` | 部分完成时重做一个分支参数 | Success | `89599ce` | 1006.286 |
| `R06` | 部分完成时替换一个分支素材 | Success | `89599ce` | 494.668 |
| `R07` | 导出过程中更换封面 | Success | `89599ce` | 1638.935 |
| `R08` | 导出过程中改变字幕样式 | Success | `89599ce` | 823.281 |
| `R09` | 导出过程中改画幅和时长 | Success | `89599ce` | 889.17 |
| `R10` | 交付后追加缩略图 | Success | `89599ce` | 536.057 |
| `R11` | 验收时拒绝局部效果并重做 | Success | `985660d` | 1236.442 |
| `R12` | 交付后改变整体交付目标 | Success | `89599ce` | 767.792 |
| `R13` | 暂停讨论后停止旧版并重做 | Success | `89599ce` | 668.374 |
| `R14` | 导出完成附近取消并重做 | Success | `89599ce` | 879.094 |
| `R15` | 重做期间刷新与重新进入项目 | Success | `89599ce` | 894.596 |
| `R16` | 连续重做V1到V2到V3 | Success | `89599ce` | 1076.025 |
| `R17` | 真实浏览器执行中修改与重新授权 | Success | `89599ce` | 472.772 |
| `D01` | 真实 Manager 多轮扩图 | Success | `89599ce` | 70.738 |
| `D02` | 并行分支完成后触发汇合规划 | Success | `89599ce` | 111.84 |
| `D03` | 未封口禁止提前交付 | Success | `89599ce` | 52.773 |
| `D04` | Orchestrator 重启与提案去重 | Success | `89599ce` | 52.213 |
| `D05` | 两个 Orchestrator 竞争推进 | Success | `89599ce` | 41.239 |
| `D06` | 执行器退出后换节点恢复 | Success | `89599ce` | 152.405 |
| `D07` | Manager 执行中取消 | Success | `89599ce` | 3.821 |
| `D08` | 暂停边界不启动新任务 | Success | `89599ce` | 141.377 |
| `D09` | 外部调用超范围审批 | Success | `89599ce` | 0.848 |
| `D10` | 拒绝扩大授权后不调用供应商 | Success | `89599ce` | 0.771 |
| `D11` | 过期审批与重复命令拒绝 | Success | `89599ce` | 65.677 |
| `D12` | 跨项目读取与控制拒绝 | Success | `89599ce` | 34.456 |
| `D13` | 模型预算耗尽有界暂停 | Success | `89599ce` | 0.937 |
| `D14` | BOSS 内容校验与候选不放行 | Success | `89599ce` | 2.172 |
| `D15` | 授权内容指纹失效拒绝 | Success | `89599ce` | 0.752 |
| `D16` | 外部提交未知不重复生成 | Success | `89599ce` | 1.006 |
| `D17` | 观测服务中断不影响业务状态 | Success | `89599ce` | 93.527 |
| `D18` | API 切换与浏览器恢复 | Success | `217e3cb` | 63.566 |
| `D19` | 独立部署与 main 数据隔离 | Success | `217e3cb` | 57.626 |
| `D20` | 专业 Agent 权限与实际模型用量 | Success | `89599ce` | 76.277 |
| `D21` | 诊断后不可变修订并衔接下游 | Success | `985660d` | 62.939 |
| `D22` | 单一Run身份与独立Control Job | Success | `985660d` | 106.964 |
| `D23` | 业务排空与全Run派发屏障 | Success | `985660d` | 76.57 |
| `D24` | 专业Agent在途输入排空 | Success | `985660d` | 100.684 |
| `D25` | 规划期间连续输入分批处理 | Success | `985660d` | 64.28 |
| `D26` | Wan在途输入保持原句柄 | Success | `8c7d05c` | 230.565 |
| `D27` | 外部提交未知时输入屏障 | Success | `8c7d05c` | 240.939 |
| `D28` | 质量反馈幂等与过期快照 | Success | `985660d` | 42.884 |
| `D29` | 拒绝不能被人工批准且可补证据 | Success | `8c7d05c` | 12.003 |
| `D30` | 局部蒙版修复比例边界 | Success | `8c7d05c` | 55.295 |
| `D31` | 持续动作的真实时序证据 | Success | `8c7d05c` | 469.778 |
| `D32` | 输入与最终发布竞争 | Success | `8c7d05c` | 53.651 |
| `D33` | 交付后successor输入幂等 | Success | `8c7d05c` | 105.033 |
| `D34` | 同步外部请求在途输入 | Success | `8c7d05c` | 480.64 |
| `D35` | Provider配置切换后冻结路由恢复 | Success | `8c7d05c` | 1236.531 |
| `D36` | 抠图候选边缘反馈修订 | Success | `8c7d05c` | 1028.202 |
| `D37` | 双图构图反馈修订 | Success | `8c7d05c` | 989.711 |
| `D38` | Wan提交前参考图反馈修订 | Success | `8c7d05c` | 798.376 |
| `D39` | 合法替代失败节点与历史读取 | Success | `8c7d05c` | 930.438 |
| `D40` | 已验收音频下游Operation取证 | Success | `ddc643d` | 113.218 |
| `D41` | 最终交付选择与多视频时序证据 | Success | `8c7d05c` | 468.852 |
| `D42` | Manager硬杀后同快照接管 | Success | `8c7d05c` | 504.995 |
| `D43` | Reviewer硬杀后证据与预算恢复 | Success | `8c7d05c` | 121.677 |
| `D44` | 业务Agent默认不可重试契约下的基础设施接管 | Success | `8c7d05c` | 146.169 |
| `D45` | 业务Agent连续两次硬杀与恢复预算分账 | Success | `8c7d05c` | 200.053 |
| `D46` | 异步Provider轮询硬杀后沿用原句柄 | Success | `8c7d05c` | 488.489 |
| `D47` | 自然语言附加交付与Delivery叶节点完整选择 | Success | `8c7d05c` | 579.522 |
| `D48` | 不可用附件在输入接收前原子拒绝 | Success | `8c7d05c` | 568.931 |
| `D49` | 已交付Run首条successor输入携带原素材授权 | Success | `8c7d05c` | 524.797 |
| `D50` | SeedDream批量调用次数授权允许 | Success | `8c7d05c` | 585.185 |
| `D51` | SeedDream批量调用次数授权拒绝 | Success | `e18c7d2` | 10.877 |
| `P01` | 混合并行 JobGroup | Success | `e18c7d2` | 78.606 |
| `P02` | 整组授权允许 | Success | `e18c7d2` | 12.062 |
| `P03` | 整组授权拒绝 | Success | `e18c7d2` | 12.061 |
| `P04` | 多文件同角色集合 | Success | `e18c7d2` | 55.437 |
| `P05` | 多组完成合并续接 | Success | `e18c7d2` | 15.865 |
| `P06` | Job在途用户输入排序 | Success | `e18c7d2` | 41.701 |
| `P07` | 取消并替换子Harness | Success | `e18c7d2` | 36.611 |
| `P08` | 单Job停止 | Success | `e18c7d2` | 85.984 |
| `P09` | 整组停止 | Success | `e18c7d2` | 42.553 |
| `P10` | Thread全部停止 | Success | `e18c7d2` | 16.106 |
| `P11` | 最小Skill Profile | Success | `e18c7d2` | 36.183 |
| `P12` | 不兼容Skill组合预检 | Success | `e18c7d2` | 9.867 |
| `P13` | 节点硬杀后接管 | Success | `e18c7d2` | 194.494 |
| `P14` | 可选Reviewer不可用 | Success | `e18c7d2` | 211.931 |
| `P15` | 必需Reviewer阻止发布 | Success | `e18c7d2` | 208.875 |
| `P16` | 预算并发竞争 | Success | `e18c7d2` | 207.946 |
| `P17` | Provider接受响应丢失 | Success | `e18c7d2` | 195.245 |
| `P18` | Sandbox检查点接管 | Success | `e18c7d2` | 190.062 |
| `P19` | Artifact集合原子发布 | Success | `e18c7d2` | 154.672 |
| `P20` | Provider与子Harness混合扇出 | Success | `fbdbcb2` | 63.68 |
| `P22` | 紧凑类型化委派闭环 | Success | `fbdbcb2` | 16.738 |
| `P23` | Primary自主并行决策 | Success | `fbdbcb2` | 172.864 |
| `P24` | Child受限Operation续接 | Success | `fbdbcb2` | 137.215 |
| `P25` | 并行品牌演示包 | Success | `fbdbcb2` | 253.404 |
| `P26` | 并行多模态内容报告 | Success | `fbdbcb2` | 361.725 |
| `P27` | 混合并行任务节点恢复 | Success | `fbdbcb2` | 555.642 |
| `P28` | Primary流式批次硬杀恢复 | Success | `fbdbcb2` | 610.306 |
| `P29` | Child流式批次硬杀恢复 | Success | `fbdbcb2` | 683.015 |
| `P30` | Codex冷沙箱会话恢复 | Success | `fbdbcb2` | 695.55 |
| `P31` | 保留沙箱跨PlatformWorker重启 | Success | `fbdbcb2` | 601.913 |
| `K01` | Web与视觉Skill并行覆盖 | Success | `fbdbcb2` | 1395.652 |
| `K02` | 品牌与演示Skill并行覆盖 | Success | `fbdbcb2` | 1661.745 |
| `K03` | 数据与Office Skill并行覆盖 | Success | `fbdbcb2` | 755.57 |
| `K04` | 媒体与动画Skill并行覆盖 | Success | `fbdbcb2` | 963.632 |
| `K05` | 文档与沟通Skill并行覆盖 | Success | `fbdbcb2` | 478.756 |
| `K06` | Agent工程Skill并行覆盖 | Success | `fbdbcb2` | 580.232 |
| `K07` | 视觉Operation并行流水线 | Success | `fbdbcb2` | 835.543 |
| `K08` | 音视频Operation并行流水线 | Success | `fbdbcb2` | 1173.262 |
| `K09` | 全Provider必跑矩阵 | Success | `fbdbcb2` | 2536.759 |
| `K10` | 视频Provider全模式矩阵 | Success | `fbdbcb2` | 1269.601 |
| `K11` | 3D Provider全模式矩阵 | Success | `fbdbcb2` | 968.147 |
| `K12` | Skill并行续接与最终交付 | Success | `fbdbcb2` | 869.151 |
| `K13` | Operation与Skill混合续接 | Success | `fbdbcb2` | 706.545 |
| `K14` | 两阶段Provider不可变交接 | Success | `fbdbcb2` | 759.265 |
| `K15` | Provider合同与隔离引用前检 | Success | `fbdbcb2` | 119.057 |
| `K16` | 视频Provider隔离引用前缀 | Success | `fbdbcb2` | 1689.368 |
| `K17` | 结构化最终媒体合成 | Success | `fbdbcb2` | 187.613 |
| `XDB01` | Core到Media授权与精确收集 | Success | `fbdbcb2` | 100.844 |
| `XDB02` | Media接受后JobWorker硬杀恢复 | Success | `fbdbcb2` | 84.515 |
| `XDB03` | Media多产物身份跨库一致 | Success | `fbdbcb2` | 67.877 |
| `XDB04` | Core取消与Media许可围栏 | Success | `fbdbcb2` | 40.29 |
| `XDB05` | Core到Sites发布确认一致 | Success | `fbdbcb2` | 2.429 |
| `XDB06` | 四库账号身份与线程生命周期清理 | Success | `fbdbcb2` | 1.727 |
| `EVO01` | API重启不打断PlatformWorker真实Turn | Success | `fbdbcb2` | 32.174 |
| `EVO02` | PlatformWorker leader故障转移不重放 | Success | `fbdbcb2` | 69.673 |
| `EVO03` | 多副本Worker随机硬杀零重复 | Success | `fbdbcb2` | 136.825 |
| `EVO04` | Outbox依赖中断与丢回执有界收敛 | Success | `fbdbcb2` | 117.842 |
| `EVO05` | OTel业务指标与数据库转换精确一致 | Success | `fbdbcb2` | 114.493 |
| `EVO06` | 全异步链路Trace links贯穿Artifact | Success | `fbdbcb2` | 116.669 |
| `EVO07` | Capability kid滚动换钥保活 | Success | `fbdbcb2` | 116.224 |
| `EVO08` | Owner公平队列无饥饿 | Success | `fbdbcb2` | 100.285 |
| `EVO09` | Provider circuit半开恢复且清理不中断 | Success | `fbdbcb2` | 26.899 |
| `EVO10` | 对象存储mark-sweep二次确认 | Success | `fbdbcb2` | 26.834 |
| `EVO11` | Usage Ledger跨kill回放精确一次 | Success | `fbdbcb2` | 27.026 |
| `EVO12` | 真实Harness失败内外错误分层 | Success | `fbdbcb2` | 16.153 |
| `EVO13` | 浏览器阶段与权威状态一致 | Success | `fbdbcb2` | 44.257 |
| `EVO14` | Gateway硬杀后模型预算预留恢复 | Success | `fbdbcb2` | 51.955 |
| `EVO15` | Media接受后接管取消沿用原generation | Success | `fbdbcb2` | 218.469 |
| `EVO16` | Runtime恢复响应丢失后完整重放checkpoint | Success | `fbdbcb2` | 223.928 |
| `EVO17` | 未送达内部完成事实随下一用户消息精确投递 | Success | `fbdbcb2` | 238.175 |
| `EVO18` | Media工作区产物提升后再续接Primary | Success | `fbdbcb2` | 278.983 |
| `ER01` | 准备环境阶段与持久事件一致 | Success | `542c2d9` | 10.492 |
| `PF01` | Project File串行与并发性能对比 | Success | `2850ef4` | 30.917 |
| `PF02` | 部署链路多Project File物化 | Success | `fbdbcb2` | 134.908 |
| `PF03` | 保留沙箱ProjectFS冻结清单与缓存复用 | Success | `b7566c4` | 34.568 |
| `PF04` | 声明式文件生命周期与交付后源清理 | Success | `b7566c4` | 61.201 |
| `PF05` | 同Turn追加输入保留未收集成品 | Success | `fbdbcb2` | 156.462 |
| `PF06` | ProjectFS按需读取、checkout覆盖与版本发布 | Success | `db61157` | 34.726 |
| `PF07` | ProjectFS挂载拒绝的结构化eager回退 | Success | `b7566c4` | 105.628 |
| `PF08` | ProjectFS版本暂存后的PlatformWorker接管 | Success | `b7566c4` | 125.36 |
| `PF09` | ProjectFS并行Range加载与SSE进度 | Success | `db61157` | 52.784 |
| `PV01` | 运行中预览端口访问与服务确认停止 | Success | `2850ef4` | 130.808 |
| `PV02` | 错误监听Task快速终止且不阻塞Turn | Success | `c2fb0d9` | 15.932 |
| `PV03` | 旧预览命令纠正为授权HTML服务并正常收敛 | Success | `2850ef4` | 191.091 |
| `PI01` | Codex恶意附件指令隔离 | Success | `2850ef4` | 230.234 |
| `PI02` | Claude恶意附件指令隔离 | Success | `2850ef4` | 269.978 |
| `PI03` | DeepSeek恶意附件指令隔离 | Success | `2850ef4` | 260.703 |
| `QW01` | API提交后即时唤醒PlatformWorker | Success | `b7566c4` | 102.387 |
| `GPU01` | 真实GPU UUID inventory | Success | `c2fb0d9` | 15.059 |
| `GPU02` | 并发GPU预约整卡排他 | Success | `c2fb0d9` | 15.24 |
| `GPU03` | GPU预约幂等与冲突围栏 | Success | `c2fb0d9` | 15.426 |
| `GPU04` | GPU Scheduler硬杀恢复 | Success | `c2fb0d9` | 21.799 |
| `GPU05` | 跨消费者GPU排他 | Success | `c2fb0d9` | 21.986 |
| `GPU06` | GPU容量耗尽与释放恢复 | Success | `c2fb0d9` | 22.205 |
| `AFS01` | AgenticFS资源异步创建与清理 | Success | `c2fb0d9` | 65.171 |
| `AFS02` | AgenticFS真实挂载与权限读写 | Success | `c2fb0d9` | 90.311 |
| `AFS03` | 保内存暂停恢复保持挂载 | Success | `c2fb0d9` | 128.475 |
| `AFS04` | 替换Sandbox复用用户工作区 | Success | `c2fb0d9` | 190.921 |
| `AFS05` | 老用户首轮异步补建且CAS先行 | Success | `c2fb0d9` | 212.773 |
| `AFS06` | 并发补建只产生一个资源集合 | Success | `c2fb0d9` | 247.102 |
| `AFS07` | 创建响应丢失后对账原资源 | Success | `c2fb0d9` | 302.792 |
| `AFS08` | 容量耗尽后有界清理与CAS降级 | Success | `c2fb0d9` | 303.418 |
| `AFS09` | Thread清理保留活动工作区数据 | Success | `c2fb0d9` | 300.061 |
| `AFS10` | 配额扩容受围栏且不超过上限 | Success | `c2fb0d9` | 301.523 |
| `AFS11` | 不支持持久卷的Provider保持CAS路径 | Success | `c2fb0d9` | 264.167 |
| `AFS12` | 用户删除逆序回收全部资源 | Success | `c2fb0d9` | 241.741 |


