# 工具回执和调用成本复验

基线 dcf1758。初次隔离复现 8 个失败用例，包括混合付费确认单重试、三个入口各两类无效 JSON 对象和未登记错误丢失上下文。没有调用付费媒体生成。

- 付费确认单重复准备时只复用首次期限。核对草稿 ID、原始摘要、原到期时间和确认后的 Job 数量。参数变化仍冲突，重试不增加授权。
- 公共注册表覆盖 12 个 CLI 的 50 项命令。普通 JSON 回执逐项检查必需字段；流式数据、本地操作和跨字段身份分别走专用校验。客户端预检不给 Host 扩权，不能替代服务端校验。
- 未登记错误只显示安全兜底。受限阶段、合法排查号、操作结果未知和清理未确认信息单独保留。保留 media_batch_delivery_pending 的专用提示。页面文案由注册表导出并校验一致性。
- 识别连续相同失败时不保存命令指纹。运行图默认折叠，展开后按顺序显示、筛选失败并分批展示。时长来自 Runtime 单调时钟。财务计费和模型 Token 不能按并行工具用时分摊。
- 回归入口为 tests/test_job_coordinator.py、tests/test_tool_receipts.py、tests/test_observability.py、tests/browser_execution_graph.cjs、web/src/ToolTimeline.test.jsx。另用 tests/run_error_checkpoints.py 和 tests/check_engineering_standards.py --postgres 检查跨模块边界。
