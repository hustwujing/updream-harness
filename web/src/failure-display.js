export const errorPhaseLabels = {
  input_validation: "输入校验",
  authorization: "授权",
  capacity: "资源调度",
  submission: "任务提交",
  status: "状态查询",
  execution: "执行",
  collection: "成果收集",
  validation: "成果校验",
  review: "质量审查",
  cancellation: "取消",
  reconciliation: "结果对账",
  cleanup: "资源清理",
  internal: "平台内部",
};

export function failureHeading(phase) {
  const stage = Object.hasOwn(errorPhaseLabels, phase) ? errorPhaseLabels[phase] : '';
  return stage && stage !== '执行' ? stage + '未完成' : '本轮执行失败';
}

export function failureText(message, action) {
  return [message, action].filter(Boolean).join(' ') || '任务未完成，请先查看已有结果。';
}
