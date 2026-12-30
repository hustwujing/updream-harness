# Vela 页面样式和布局回归

本次检查覆盖聊天和任务中心共用的 Web UI。视觉基准见 `web/src/vela.css` 和
`web/src/surfaces.css`，运行图布局见 `web/src/studio.css`。正文和编辑器按用途保留各自字体。
预览文件内容、终端字符网格和第三方页面不继承表单样式。

| 页面或操作 | 检查项 | 回归入口（tests/） |
| --- | --- | --- |
| 首页、侧栏、历史记录、示例库 | 空会话无运行图、草稿恢复、抽屉关闭后不遮挡操作、长标题 | browser_vela_examples.cjs、browser_thread_navigation.cjs |
| 会话标题和排队 | 初始标题、更新、搜索和刷新一致，排队原因变化后能切换到真实准备阶段 | browser_thread_title.cjs、browser_queue_reason.cjs |
| 进度胶囊与工作区 | 文字变化不带动相邻控件，结束只收起一次，窄屏与桌面偏好独立 | browser_status_chip.cjs、browser_workspace_layout.cjs |
| 对话、执行明细、输入与问答 | 字符数对齐、长消息、工具错误、等待确认、重复提交、重试 | browser_input_timeline.cjs、browser_character_progress.cjs、browser_tool_failure.cjs、browser_interaction_lock.cjs |
| 图片、视频、音频、3D 确认 | 模型、参考素材、风险说明、长提示词、主次按钮、保存中锁定 | browser_media_confirmation.cjs、browser_media_batch_confirmation.cjs、browser_media_model_choices.cjs |
| 站点、并行任务与多个确认区 | 确认范围、整组启动、横屏输入框可见、不同类型同时出现 | browser_site_deployment.cjs、browser_job_confirmation.cjs、browser_layout_matrix.cjs |
| 运行图 | 分组、缩放、拖动、长阶段耗时列表、选中节点、详情边界 | browser_execution_graph.cjs、browser_task_mode.cjs |
| 任务中心 | 提交、历史分页、进度、确认明细、恢复和成果 | browser_task_mode.cjs、browser_task_result_recovery.cjs |
| 工作区、沙箱和预览 | 切换、文件版本、终端、链接、图片、文档和三维预览 | browser_sandbox_workbench.cjs、browser_project_files.cjs、browser_media_gallery.cjs、browser_document_previews.cjs、browser_model3d_preview.cjs |
| 账号和个人 Skill | 登录、表单报错、权限差异、列表、编辑、对话中选择和删除 | browser_auth.cjs、browser_user_skills.cjs、browser_conversation_skills.cjs、browser_chat_skill_delete.cjs |

[统一检查](coding-standards.md)的 `--web` 覆盖标题、排队、追加消息顺序、胶囊、工作区、确认布局矩阵和运行图七组脚本。它用临时构建，结束后清理截图。需要留图或检查其他页面时按下文单独执行。另查进度图标与标题在同一行垂直居中、字号切换后不重叠，胶囊的宽度断言无法证明这些视觉细节。

## 关键反例

- 1280 像素窗口下，原运行图左栏右边界约为 910 像素，完整耗时列表把画布撑到 1667 像素。
  画布列现在允许收缩，阶段列表在剩余宽度内独立横向滚动。任务页的运行图通过 portal 挂在文档根节点下，
  避免任务表单的控件样式影响图内操作。测试在缩放前后、滚动耗时栏及切换窗口时比较实际边界。
- 旧媒体卡片按字符数决定是否展开，窄屏实际截断可能比阈值更早。现在根据渲染高度显示展开入口。
  切换宽度后复测文本完整性、按钮可点击性及请求版本。排版变化不应改变草稿、确认次数或发起生成。
- 844 × 390 窗口中同时存在多项确认时，输入框曾被挤出视口。现将待处理区放在独立滚动容器中。
  移动端抽屉收起时不接收点击，标题和状态分行显示。

## 复测

运行 `npm --prefix web test` 和 `npm --prefix web run build` 后，用本地静态服务器提供
`web/dist`。设置 `TEST_BASE_URL`、`NODE_PATH`、`PLAYWRIGHT_BROWSERS_PATH`，运行上表对应的 Node 脚本。
`browser_layout_matrix.cjs` 使用模拟数据组合 4 种确认场景和 9 种视口，宽度包括
320、390、520、701、768、844、1024、1280、1440。设置 `TEST_EVIDENCE_ROOT` 可保存部分截图。
`browser_execution_graph.cjs` 使用包含 16 个阶段的样本，检查画布和缩放按钮没有越过详情栏。
用 `PYTHONPATH=src .venv/bin/python tests/run_browser_approval_race.py --switch-stress` 验证双页确认冲突和切换稳定性。

这些回归使用 Chromium 模拟视口和隔离测试数据，未覆盖所有浏览器、系统字体与外部嵌入内容。

## 可调工作区

使用 `tests/browser_workspace_layout.cjs` 验证左右拖动、键盘微调、宽度上下限、双击恢复、
草稿保留、刷新恢复、专注阅读及触屏上下拖动。桌面分隔线使用像素宽度，窄屏（不超过 820 像素）
使用独立的底部抽屉高度。两项偏好分别保存在本浏览器中，窗口变窄只限制当前显示值。
布局组件不得重新挂载输入框，也不得通过拖动或切换标签页发起任务。

桌面工作区默认常驻，启动任务、收到工具步骤、任务结束及切换会话都不自动开合。
手动收起或展开的选择通过本浏览器的 `vela.workspace.desktop.open` 保存。
窄屏抽屉默认收起，操作不影响桌面偏好。专注阅读临时隐藏工作区，退出时恢复。
顶部进度按钮为常见状态留出足够宽度，长文字可悬停查看。状态、耗时和字符数以服务端记录为准。
确认请求先显示摘要，展开后才能操作。回归时验证摘要本身不发起提交，旧版本确认仍由后端拒绝。
