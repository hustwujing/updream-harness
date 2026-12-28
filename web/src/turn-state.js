const terminalStages={COMPLETED:'completed',WAITING_USER:'blocked',FAILED:'blocked',
 CANCELLED:'cancelled',PAUSED:'blocked'};
const environmentFields=['environment_phase','environment_current','environment_total',
 'environment_bytes_current','environment_bytes_total'];
const sandboxWaitPhases=['allocating_sandbox','reconciling_sandbox','retiring_sandbox'];

// A closing Turn remains visible until cleanup finishes. Only the server can
// confirm that an apparently open Turn is still accepting appended input.
export function shouldQueueNextTurn(turn){
 return ['DRAINING_INPUTS','CHECKPOINTING','CLEANING'].includes(turn?.state);
}

function applyPayload(turn,payload){
 if(Object.hasOwn(terminalStages,turn.state))return turn;
 let next={...turn};
 if(typeof payload?.environment_phase==='string'&&payload.environment_phase){
  const saving=['saving_outputs','saving_checkpoint','verifying_checkpoint'].includes(payload.environment_phase);
  if(turn.state==='CLEANING'||(turn.state==='CHECKPOINTING'&&!saving))return turn;
  next.environment_phase=payload.environment_phase;
  for(const key of environmentFields.slice(1)){
   if(Number.isFinite(Number(payload[key])))next[key]=Number(payload[key]);
  }
  const waitingForSandbox=sandboxWaitPhases.includes(payload.environment_phase);
  if(saving){
   next.state='CHECKPOINTING';
   next.execution_stage='collection';
   return next;
  }
  next.execution_stage=waitingForSandbox?'sandbox_wait':'environment_restore';
  if(next.state==='QUEUED')next.state=waitingForSandbox?'RESTORING':'STARTING';
 }
 if(typeof payload?.state==='string'&&payload.state){
  next.state=payload.state;
  next.execution_stage=payload.state==='QUEUED'?'queued':payload.state==='RESTORING'
   ?'sandbox_wait':payload.state==='STARTING'?'environment_restore':payload.state==='RUNNING'
   ?'harness':['CHECKPOINTING','CLEANING'].includes(payload.state)?'collection':terminalStages[payload.state]||next.execution_stage;
  if(!['RESTORING','STARTING'].includes(payload.state)){
   for(const key of environmentFields)delete next[key];
  }
 }
 return next;
}

export function recordTurnStateEvent(overlays,value){
 if(!value||typeof value.turn_id!=='string'||!value.turn_id||
   !Number.isInteger(value.sequence)||value.sequence<1||
   !value.payload||typeof value.payload!=='object')return overlays;
 const current=overlays.get(value.turn_id);
 if(current&&current.sequence>=value.sequence)return overlays;
 const next=new Map(overlays);next.set(value.turn_id,{sequence:value.sequence,payload:value.payload});
 return next;
}

export function mergeTurnStateEvents(turns,overlays){
 return turns.map(turn=>{
  const event=overlays.get(turn.id);return event?applyPayload(turn,event.payload):turn;
 });
}
