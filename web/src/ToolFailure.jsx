import React from 'react';
import './tool-failure.css';

const reasons = new Map([
  ['tool_timeout', '工具等待响应超时。请先核对原任务状态。'],
  ['tool_connection_failed', '工具连接中断。请检查原任务是否已收到请求。'],
  ['tool_receipt_invalid', '工具返回的结果不完整，暂时无法确认操作成功。'],
  ['tool_input_invalid', '工具参数格式有误。请核对 JSON、必填项和字段类型。'],
  ['tool_service_unavailable', '工具服务暂时不可用，请稍后查看原任务状态。'],
  ['tool_request_failed', '工具请求未完成，请检查参数和任务状态。'],
  ['tool_access_denied', '当前任务没有执行该操作的权限，请核对授权范围。'],
  ['tool_not_found', '找不到目标，请检查文件或任务是否仍存在。'],
  ['tool_state_conflict', '目标状态已变化，请先刷新再操作。'],
  ['tool_rate_limited', '请求过于频繁，请稍后查看原任务。'],
  ['tool_local_io_failed', '读写文件失败，请检查目录、权限和可用空间。'],
  ['artifact_digest_mismatch', '文件内容校验失败。请重新获取原成果，无需重新生成。'],
  ['artifact_size_mismatch', '文件传输不完整。请重新获取原成果，无需重新生成。'],
  ['artifact_stage_failed', '成果暂存失败，请检查原任务的文件和发布状态。'],
  ['file_source_missing', '找不到源文件。请核对文件路径和名称。'],
  ['file_source_absolute_required', '请使用源文件的完整路径。'],
  ['file_source_outside_workspace', '源文件不在允许的工作目录中，请先移入工作区。'],
  ['file_cleanup_source_invalid', '只能清理工作目录中的源文件。请保留原文件再交付。'],
  ['file_link_not_allowed', '文件路径包含链接，请选择实际文件。'],
  ['file_source_not_regular', '请选择独立的普通文件。'],
  ['file_source_changed', '源文件在交付期间发生变化，请等写入完成后核对版本。'],
  ['file_permission_denied', '没有文件读写权限，请检查工作目录。'],
  ['file_storage_full', '存储空间不足，请清理不再使用的临时文件。'],
  ['file_io_failed', '文件读写未完成，请检查原文件和可用空间。'],
  ['file_path_invalid', '文件路径不符合要求，请使用工作区内的有效路径。'],
  ['projectfs_not_configured', '当前环境不支持按需访问项目文件，请查看已同步的项目文件。'],
  ['projectfs_file_not_found', '当前任务版本中没有该文件，请核对文件名。'],
  ['projectfs_access_denied', '当前任务无权读取该项目文件。'],
  ['projectfs_cache_capacity_exceeded', '项目文件缓存空间不足，请分批处理文件。'],
  ['media_draft_idempotency_conflict', '同一请求的素材或参数已变化，请核对原确认单。'],
  ['site_draft_idempotency_conflict', '发布内容已变化，请核对原站点草稿。'],
  ['media_draft_delivery_pending', '媒体草稿仍在确认中，请等待原确认单。'],
  ['site_draft_delivery_pending', '站点草稿仍在确认中，请等待原确认单。'],
  ['media_batch_empty', '当前没有可提交的媒体草稿，请先检查准备步骤。'],
  ['media_batch_sealed', '当前批次已提交，请查看原批次的进度。'],
  ['media_output_unavailable', '成果暂时无法下载，请稍后获取原成果。'],
  ['preview_readiness_failed', '预览服务未就绪，请检查服务日志和监听端口。'],
  ['preview_not_externally_bound', '预览服务只在本地监听，请按预览要求调整监听地址。'],
  ['background_job_not_found', '未找到后台任务，请刷新任务列表。'],
  ['background_wait_incomplete', '等待中断，请查看原后台任务的状态。'],
  ['background_runtime_unavailable', '暂时无法连接后台环境，请稍后查看任务状态。'],
  ['task_decision_conflict', '本轮已有不同的任务决定，请先核对原记录。'],
  ['task_decision_reason_required', '请补充任务未完成的原因。'],
  ['public_activity_limit_exceeded', '本轮进度更新已达上限，后续请合并进度。'],
  ['user_skill_script_timeout', '技能脚本运行超时，请检查脚本或缩小处理范围。'],
  ['user_skill_not_found', '未找到技能，请检查是否已启用。'],
  ['job_child_network_denied', '子任务没有访问该网站的权限。请由主任务获取获准的资料，再作为输入交给子任务。'],
  ['job_incompatible_runtime_requirements', '子任务的技能或依赖无法在同一环境运行。请检查兼容组合，或拆分独立步骤。'],
  ['request_invalid', '请求参数校验未通过。请核对必填字段、参数类型和允许的取值。'],
  ['job_adapter_must_match_descriptor_id', '任务类型与执行器不匹配。请按任务目录中的模板重新填写。'],
  ['provider_preflight_invalid_reference_bindings_mismatch', '参考素材与任务输入不匹配。请核对素材和用途。'],
]);

function parse(value) {
  if (typeof value !== 'string' || value.length > 65536) return value;
  try { return JSON.parse(value); } catch { return value; }
}

function commandOf(row) {
  const detail = parse(row.payload?.detail);
  const args = parse(detail?.arguments);
  const command = row.payload?.result?.command ?? detail?.command ?? detail?.cmd ?? args?.command ?? args?.cmd;
  return typeof command === 'string' ? command : '';
}

// Only compare within one displayed run. A successful shell exit cannot prove
// that the underlying business request was accepted.
export function laterSuccessfulCommands(rows) {
  const successes = new Set(), matched = new Set();
  for (let i = rows.length - 1; i >= 0; i--) {
    const row = rows[i], result = row.payload?.result;
    if (!row.id || !row.turn_id || !result?.command || typeof result.command !== 'string' || result.truncated) continue;
    const key = JSON.stringify([row.turn_id, row.payload._execution_id, result.cwd, result.command]);
    if (row.status === 'completed' && result.exitCode === 0 && !row.payload.is_error && !failureCode(row)) successes.add(key);
    if (row.status === 'failed' && successes.has(key)) matched.add(row.id);
  }
  return matched;
}

function failureCode(row) {
  const payload = row.payload || {}, result = payload.result;
  const output = result?.aggregatedOutput || result?.stderr || result?.stdout || result;
  // CLI errors can precede a Python traceback. Never echo arbitrary diagnostics.
  const envelope = typeof output === 'string' ? parse(output.slice(0, 4096).trimStart().split('\n', 1)[0]) : output;
  return [payload.error_code, payload.code, result?.error_code, result?.detail, envelope?.detail, envelope?.error_code, envelope?.code, envelope?.error?.code, envelope?.detail?.code]
    .find(value => reasons.has(value));
}

export function failureDetail(row) {
  const code = failureCode(row);
  const exit = row.payload?.result?.exitCode ?? row.payload?.result?.exit_code;
  const command = commandOf(row);
  const base = reasons.get(code) || (command ? '命令执行失败' : '工具执行失败');
  const reason = row.payload?.tool_cleanup_pending ? base+' 停止操作尚未确认，请先查看原服务。'
    : row.payload?.tool_outcome_unknown ? base+' 操作可能已生效，请勿重复提交。' : base;
  const requestId = /^[a-f0-9]{32}$/.test(row.payload?.tool_request_id || '') ? row.payload.tool_request_id : '';
  const safeCommand = command
    .replace(/\/workspace\/tmp\/turn-files\/[a-f0-9]{32}\//gi, './')
    .replace(/\/workspace\/(?:project|outputs|tmp)\//g, './')
    .replace(/https?:\/\/[^\s"']+/gi, '[链接]')
    .replace(/sk-[\w-]{12,}/g, '[已隐藏]')
    .split('\n').map(line => /authorization|bearer\s|api[_-]?key|password|secret|token|cookie/i.test(line) ? '[敏感参数已隐藏]' : line).join('\n');
  return {reason, code, requestId, exit: Number.isInteger(exit) ? exit : null, command: safeCommand};
}

export default function ToolFailure({item, laterSuccess}) {
  const {reason, code, requestId, exit, command} = failureDetail(item);
  return <div className="tool-failure">
    <p>{reason}{exit !== null && !code && `（退出码 ${exit}）`}</p>
    {laterSuccess && <span>同一命令随后执行成功</span>}
    {(command || code) && <details>
      <summary>查看失败详情</summary>
      {code && <div>{code}{exit !== null && ` · 退出码 ${exit}`}</div>}
      {requestId && <div>排查编号 {requestId}</div>}
      {command && <pre>{command}</pre>}
    </details>}
  </div>;
}
