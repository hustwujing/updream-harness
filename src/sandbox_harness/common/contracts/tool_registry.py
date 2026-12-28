"""Shared, non-authorizing CLI metadata. No service or Runtime dependencies."""
from __future__ import annotations

# Required success fields per command. Checks that depend on caller identity,
# cryptographic digests or cross-field relationships stay at the call site.
# Separate local and streamed results from ordinary JSON receipts.
COMMANDS = {
    "artifact": {"emit":"artifact_id job_id generation sha256 size","fetch":"@stream"},
    "background": {"start":"id status","status":"id status","wait":"@stream",
                   "list":"items","cancel":"id status","stop":"id status"},
    "file": {"allocate":"path role","deliver":"path size sha256 cleanup_source",
             "checkout":"checkout_id path source_path","publish":"source_path sha256 size staged"},
    "interact": {"approval":"interaction_id action","question":"interaction_id action"},
    "job": {"guide":"@local","catalog":"capabilities","prepare":"mode","delegate":"mode","edit":"id",
            "draft":"id","group":"group jobs","job":"id","inspect":"artifact_id sha256 size",
            "cancel-group":"jobs","cancel-job":"id"},
    "media": {"preflight":"@local","guide":"@local","prepare":"id requires_confirmation","commit":"status draft_count","status":"id",
              "catalog":"models","cancel":"id","fetch":"@stream","promote":"job_id output_role"},
    "preview": {"start":"id status","status":"id status","stop":"id status"},
    "progress": {"publish":"accepted replayed"},
    "review": {"submit":"mode"},
    "site": {"prepare":"id","status":"id"},
    "skill": {"list":"skills","use":"skill_id root","run":"skill_id root script",
              "audit":"@local","pack":"@local","enable-request":"action",
              "disable-request":"action","delete-request":"action"},
    "task": {key:"accepted replayed" for key in ("complete","continue","action-required","fail")},
}
READS = frozenset("""
artifact.fetch background.list background.status background.wait job.catalog job.draft job.group
job.job job.inspect job.guide media.guide media.preflight media.catalog media.status media.fetch preview.status site.status skill.list skill.audit
""".split())
TOOLS = frozenset(COMMANDS) | {"browser-screenshot","browser-render","transcribe"}
PHASES = frozenset(("input_validation","submission","status","execution","collection","validation","cleanup"))
ERRORS = {
    "tool_timeout": "工具等待响应超时。请先核对原任务状态。",
    "tool_connection_failed": "工具连接中断。请检查原任务是否已收到请求。",
    "tool_receipt_invalid": "工具返回的结果不完整，暂时无法确认操作成功。",
    "tool_input_invalid": "工具参数格式有误。请核对 JSON、必填项和字段类型。",
    "tool_service_unavailable": "工具服务暂时不可用，请稍后查看原任务状态。",
    "tool_request_failed": "工具请求未完成，请检查参数和任务状态。",
    "tool_access_denied": "当前任务没有执行该操作的权限，请核对授权范围。",
    "tool_not_found": "找不到目标，请检查文件或任务是否仍存在。",
    "tool_state_conflict": "目标状态已变化，请先刷新再操作。",
    "tool_rate_limited": "请求过于频繁，请稍后查看原任务。",
    "tool_local_io_failed": "读写文件失败，请检查目录、权限和可用空间。",
    "artifact_digest_mismatch": "文件内容校验失败。请重新获取原成果，无需重新生成。",
    "artifact_size_mismatch": "文件传输不完整。请重新获取原成果，无需重新生成。",
    "artifact_stage_failed": "成果暂存失败，请检查原任务的文件和发布状态。",
    "file_source_missing": "找不到源文件。请核对文件路径和名称。",
    "file_source_absolute_required": "请使用源文件的完整路径。",
    "file_source_outside_workspace": "源文件不在允许的工作目录中，请先移入工作区。",
    "file_cleanup_source_invalid": "只能清理工作目录中的源文件。请保留原文件再交付。",
    "file_link_not_allowed": "文件路径包含链接，请选择实际文件。",
    "file_source_not_regular": "请选择独立的普通文件。",
    "file_source_changed": "源文件在交付期间发生变化，请等写入完成后核对版本。",
    "file_permission_denied": "没有文件读写权限，请检查工作目录。",
    "file_storage_full": "存储空间不足，请清理不再使用的临时文件。",
    "file_io_failed": "文件读写未完成，请检查原文件和可用空间。",
    "file_path_invalid": "文件路径不符合要求，请使用工作区内的有效路径。",
    "projectfs_not_configured": "当前环境不支持按需访问项目文件，请查看已同步的项目文件。",
    "projectfs_file_not_found": "当前任务版本中没有该文件，请核对文件名。",
    "projectfs_access_denied": "当前任务无权读取该项目文件。",
    "projectfs_cache_capacity_exceeded": "项目文件缓存空间不足，请分批处理文件。",
    "media_draft_idempotency_conflict": "同一请求的素材或参数已变化，请核对原确认单。",
    "site_draft_idempotency_conflict": "发布内容已变化，请核对原站点草稿。",
    "media_draft_delivery_pending": "媒体草稿仍在确认中，请等待原确认单。",
    "site_draft_delivery_pending": "站点草稿仍在确认中，请等待原确认单。",
    "media_batch_empty": "当前没有可提交的媒体草稿，请先检查准备步骤。",
    "media_batch_sealed": "当前批次已提交，请查看原批次的进度。",
    "media_output_unavailable": "成果暂时无法下载，请稍后获取原成果。",
    "preview_readiness_failed": "预览服务未就绪，请检查服务日志和监听端口。",
    "preview_not_externally_bound": "预览服务只在本地监听，请按预览要求调整监听地址。",
    "background_job_not_found": "未找到后台任务，请刷新任务列表。",
    "background_wait_incomplete": "等待中断，请查看原后台任务的状态。",
    "background_runtime_unavailable": "暂时无法连接后台环境，请稍后查看任务状态。",
    "task_decision_conflict": "本轮已有不同的任务决定，请先核对原记录。",
    "task_decision_reason_required": "请补充任务未完成的原因。",
    "public_activity_limit_exceeded": "本轮进度更新已达上限，后续请合并进度。",
    "user_skill_script_timeout": "技能脚本运行超时，请检查脚本或缩小处理范围。",
    "user_skill_not_found": "未找到技能，请检查是否已启用。",
    "job_child_network_denied": "子任务没有访问该网站的权限。请由主任务获取获准的资料，再作为输入交给子任务。",
    "job_incompatible_runtime_requirements": "子任务的技能或依赖无法在同一环境运行。请检查兼容组合，或拆分独立步骤。",
    "native_access_denied":"此前访问被拒绝，请核对素材权限或直接上传。",
    "native_path_missing":"找不到文件或目录，请检查输入路径和上一步产物。",
    "native_dependency_missing":"命令或依赖缺失，请检查运行环境。",
    "native_timeout":"命令超时，请缩小处理范围并检查已有结果。",
    "native_render_failed":"媒体处理失败，请检查编码器和滤镜参数。",
    "native_assertion_failed":"脚本校验未通过，请检查中间结果。",
    "request_invalid": "请求参数校验未通过。请核对必填字段、参数类型和允许的取值。",
    "job_adapter_must_match_descriptor_id": "任务类型与执行器不匹配。请按任务目录中的模板重新填写。",
    "provider_preflight_invalid_reference_bindings_mismatch": "参考素材与任务输入不匹配。请核对素材和用途。",
    "media_batch_delivery_pending": "媒体批次仍在核对，请查看原确认单，不要重新提交。",
    "media_batch_identity_conflict": "媒体批次信息与原请求不符，请核对已提交的批次。",
    "idempotency_conflict": "请求内容与原确认单不一致，请先核对原任务。",
    "tool_unknown_failure": "工具报告了尚未登记的错误。请核对原任务状态，必要时提供排查编号。",
    "background_request_failed": "后台请求未完成，请检查原任务状态。",
    "user_skill_not_available": "当前任务无法使用此技能，请检查技能版本和启用状态。",
    "projectfs_checkout_invalid": "请从本轮已载入的项目文件中选择要编辑的文件。",
    "projectfs_publish_invalid": "请先签出文件并核对修改，再发布当前版本。"
}


def browser_registry():
    return {"errors":ERRORS,"tools":sorted(TOOLS)}
