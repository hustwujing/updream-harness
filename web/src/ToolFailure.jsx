import React from 'react';
import './tool-failure.css';

import registry from './tool-contracts.json';

const reasons = new Map(Object.entries(registry.errors));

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
  const count=row.payload?.tool_failure_streak;
  const recent=row.payload?.tool_recent_failures;
  const repeat=Number.isInteger(count)&&count>=2?'相同调用已连续失败 '+count+' 次。':
    Number.isInteger(recent)&&recent>1?'近期相同调用已失败 '+recent+' 次。':'';
  const reason = repeat+(row.payload?.tool_cleanup_pending ? base+' 停止操作尚未确认，请先查看原服务。'
    : row.payload?.tool_outcome_unknown ? base+' 操作可能已生效，请勿重复提交。' : base);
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
