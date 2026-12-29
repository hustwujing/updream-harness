const labels={
 allocating_sandbox:'领取并启动沙箱',
 reconciling_sandbox:'正在确认沙箱创建结果',
 retiring_sandbox:'等待旧沙箱回收',
 configuring_runtime:'准备 Runtime',
 restoring_checkpoint:'恢复 Checkpoint',
 verifying_project_files:'核对项目文件',
 reusing_project_files:'复用项目文件',
 updating_project_files:'更新项目文件',
 adding_project_files:'新增项目文件',
 deleting_project_files:'删除项目文件',
 materializing_project_files:'准备项目文件',
 mounting_project_files:'挂载按需项目文件',
 restoring_user_skills:'恢复个人 Skill',
 materializing_input:'准备本轮输入',
 starting_harness:'启动 Harness',
 saving_outputs:'保存成果',
 saving_checkpoint:'保存工作区',
 verifying_checkpoint:'校验并提交工作区',
};

function bytes(value){
 const amount=Math.max(0,Number(value||0));
 if(amount<1024)return `${amount} B`;
 if(amount<1024*1024)return `${(amount/1024).toFixed(1)} KiB`;
 if(amount<1024*1024*1024)return `${(amount/1024/1024).toFixed(1)} MiB`;
 return `${(amount/1024/1024/1024).toFixed(2)} GiB`;
}

export function environmentStageLabel(turn){
 if(!turn||!['sandbox_wait','environment_restore','collection'].includes(turn.execution_stage))return '';
 const closing=['saving_outputs','saving_checkpoint','verifying_checkpoint'].includes(turn.environment_phase);
 if(closing!==(turn.execution_stage==='collection')||closing&&turn.state!=='CHECKPOINTING')return '';
 const label=labels[turn.environment_phase];if(!label)return '';
 const current=Number(turn.environment_current||0),total=Number(turn.environment_total||0),
  byteCurrent=Number(turn.environment_bytes_current||0),byteTotal=Number(turn.environment_bytes_total||0);
 if(['reusing_project_files','updating_project_files','adding_project_files',
  'deleting_project_files','materializing_project_files','mounting_project_files',
  'restoring_user_skills'].includes(turn.environment_phase)&&total>0){
  const size=byteTotal>0?` · ${bytes(byteCurrent)}/${bytes(byteTotal)}`:'';
  return `${label} ${current}/${total}${size}`;
 }
 if(turn.environment_phase==='restoring_checkpoint'&&byteTotal>0)return `${label} · ${bytes(byteTotal)}`;
 if(turn.environment_phase==='saving_checkpoint'&&byteTotal>0)return label+' · '+bytes(byteCurrent)+'/'+bytes(byteTotal);
 if(['saving_outputs','materializing_input'].includes(turn.environment_phase)&&total>0){
  const size=byteTotal>0?` · ${bytes(byteCurrent)}/${bytes(byteTotal)}`:'';
  return `${label} ${current}/${total}${size}`;
 }
 return label;
}

export function queuedStageLabel(turn,activeTurn){
 if(turn?.execution_stage!=='queued')return '';
 if(turn.cancel_requested)return '正在取消';
 if(turn.admitted_at)return '已调度，准备启动';
 if(turn.queue_reason==='owner_limit'){
  return turn.queue_owner_limit>0?`等待其他会话完成（并发上限 ${turn.queue_owner_limit}）`:'等待其他会话完成';
 }
 const reason={previous_turn:'等待前一轮完成',global_limit:'平台繁忙，等待执行名额',
  sandbox_capacity:'等待沙箱资源',cleanup:'等待旧沙箱回收',paused:'等待会话恢复',dispatch:'等待调度'};
 return reason[turn.queue_reason]||(activeTurn&&activeTurn.id!==turn.id?'等待前一轮完成':'等待调度');
}

export function preModelStageLabel(turn,activeTurn){
 const factual=environmentStageLabel(turn)||queuedStageLabel(turn,activeTurn);
 if(factual)return factual;
 return ({sandbox_wait:'等待沙箱',environment_restore:'准备运行环境',
  recovery:'恢复执行',harness:'等待模型响应',provider:'等待外部服务',
  collection:'收集成果'})[turn?.execution_stage]||
  ({QUEUED:'等待调度',RESTORING:'领取并启动沙箱',STARTING:'准备运行环境',
   RUNNING:'等待模型响应'})[turn?.state]||'准备执行';
}
