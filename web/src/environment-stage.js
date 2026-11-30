const labels={
 allocating_sandbox:'分配沙箱',
 configuring_runtime:'配置 Runtime',
 restoring_checkpoint:'恢复 Checkpoint',
 materializing_project_files:'准备项目文件',
 materializing_input:'准备本轮输入',
 starting_harness:'启动 Harness',
};

function bytes(value){
 const amount=Math.max(0,Number(value||0));
 if(amount<1024)return `${amount} B`;
 if(amount<1024*1024)return `${(amount/1024).toFixed(1)} KiB`;
 if(amount<1024*1024*1024)return `${(amount/1024/1024).toFixed(1)} MiB`;
 return `${(amount/1024/1024/1024).toFixed(2)} GiB`;
}

export function environmentStageLabel(turn){
 if(!turn||!['sandbox_wait','environment_restore'].includes(turn.execution_stage))return '';
 const label=labels[turn.environment_phase];if(!label)return '';
 const current=Number(turn.environment_current||0),total=Number(turn.environment_total||0),
  byteCurrent=Number(turn.environment_bytes_current||0),byteTotal=Number(turn.environment_bytes_total||0);
 if(turn.environment_phase==='materializing_project_files'&&total>0){
  const size=byteTotal>0?` · ${bytes(byteCurrent)}/${bytes(byteTotal)}`:'';
  return `${label} ${current}/${total}${size}`;
 }
 if(turn.environment_phase==='restoring_checkpoint'&&byteTotal>0)return `${label} · ${bytes(byteTotal)}`;
 if(turn.environment_phase==='materializing_input'&&total>0)return `${label} 0/${total}`;
 return label;
}
