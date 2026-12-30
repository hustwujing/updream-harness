// Concurrent children keep emitting model steps against their respective
// origin Turns. Keep first appearance order and preserve each Turn's chronology.
export function groupTranscriptItems(items){
 const byTurn=new Map();
 for(const item of items){
  const turnId=item.turn_id;
  if(!byTurn.has(turnId))byTurn.set(turnId,{turnId,items:[]});
  byTurn.get(turnId).items.push(item);
 }
 return [...byTurn.values()];
}

// The API already orders Items by their durable sequence. A follow-up
// starts another exchange inside this Turn, even while its input is pending.
export function turnExchanges(items){
 const exchanges=[];
 let current;
 for(const item of items){
  const user=item.type==='user_message';
  if(user&&(item.payload?.internal||item.summary.startsWith('[media_group_completed]')))continue;
  if(!user&&item.type!=='agent_message'&&item.type!=='artifact')continue;
  if(user||!current){
   current={id:item.id,user:user?item:null,replies:[],artifacts:[]};
   exchanges.push(current);
  }
  if(item.type==='agent_message')current.replies.push(item);
  if(item.type==='artifact')current.artifacts.push(item);
 }
 return exchanges;
}

// Keep the current speaker while a follow-up arrives during streamed output.
export function runningExchangeIndex(exchanges,turn){
 if(!['QUEUED','RESTORING','STARTING','RUNNING','DRAINING_INPUTS'].includes(turn?.state)||
    (turn.state==='QUEUED'&&turn.queue_reason==='previous_turn'))return -1;
 const latest=exchanges.at(-1);
 if(!latest)return -1;
 if(latest.replies.length)return exchanges.length-1;
 const previous=exchanges.findLastIndex(exchange=>exchange.replies.length>0);
 const user=latest.user;
 if(!user||user.status==='failed'||['failed','unknown'].includes(user.payload?.input_status)||
    exchanges[previous]?.replies.at(-1)?.status==='in_progress')return previous;
 return exchanges.length-1;
}

export function recordLiveTranscript(overlays,value){
 if(!value||typeof value.execution_id!=='string'||!Array.isArray(value.parts))return overlays;
 const target=value.item_id?`item:${value.item_id}`:`execution:${value.execution_id}`;
 const next=new Map(overlays),current=new Map(next.get(target)||[]);
 for(const part of value.parts){
  if(Number.isInteger(part?.sequence)&&part.sequence>0&&typeof part.text==='string')current.set(part.sequence,part.text);
 }
 next.set(target,current);return next;
}

function validModelCharacterProgress(value){
 return Boolean(value&&typeof value.model_request_id==='string'&&
  Number.isInteger(value.output_characters)&&value.output_characters>=0&&
  Number.isInteger(value.response_characters)&&
  value.response_characters>=value.output_characters);
}

export function recordModelCharacterProgress(overlays,value){
 if(!validModelCharacterProgress(value))return overlays;
 const next=new Map(overlays),current=next.get(value.model_request_id)||{
  output_characters:0,response_characters:0};
 next.set(value.model_request_id,{output_characters:Math.max(current.output_characters,
  value.output_characters),response_characters:Math.max(current.response_characters,
  value.response_characters)});return next;
}

export function mergeModelCharacterProgress(items,overlays){
 const retained=new Map(overlays),values=items.map(item=>{
  const requestId=item?.payload?.model_request_id,progress=retained.get(requestId);
  if(!progress)return item;
  const output=Math.max(0,Number(item.payload.output_characters||0));
  const response=Math.max(output,Number(item.payload.response_characters||0));
  if(output>=progress.output_characters&&response>=progress.response_characters){
   retained.delete(requestId);
   return item;
  }
  return {...item,payload:{...item.payload,
   output_characters:Math.max(output,progress.output_characters),
   response_characters:Math.max(response,progress.response_characters)}};
 });return {items:values,overlays:retained};
}

export function applyModelCharacterProgress(items,value){
 return mergeModelCharacterProgress(items,
  recordModelCharacterProgress(new Map(),value)).items;
}

export function mergeLiveTranscript(items,overlays){
 const retained=new Map(overlays),values=items.map(item=>{
  if(item.type!=='agent_message')return item;
  const execution=String(item.payload?._execution_id||''),target=`item:${item.id}`,
   fallback=`execution:${execution}`,parts=retained.get(target)||retained.get(fallback),
   overlayKey=retained.has(target)?target:fallback;
  if(!execution||!parts)return item;
  const committed=Number(item.payload?._runtime_sequence||0),remaining=new Map(
   [...parts].filter(([sequence])=>sequence>committed).sort((a,b)=>a[0]-b[0]));
  if(remaining.size)retained.set(overlayKey,remaining);else retained.delete(overlayKey);
  const applied=Math.max(committed,Number(item.payload?._live_sequence||0)),fresh=[...remaining]
   .filter(([sequence])=>sequence>applied);
  return fresh.length?{...item,summary:item.summary+fresh.map(([,text])=>text).join(''),
   payload:{...item.payload,_live_sequence:fresh.at(-1)[0]}}:item;
 });
 return {items:values,overlays:retained};
}


// The API includes CREATED and QUEUED in remaining_jobs, even before a Worker
// claims them. Keep capacity waits separate and cap all buckets at the total.
export function jobWaitCounts(wait){
 const progress=wait.progress||{};
 const remaining=Math.max(0,(progress.total||0)-(progress.terminal||0)-(progress.paused||0));
 const capacity=Math.min(remaining,Math.max(0,progress.capacity_waiting||0));
 const queued=Math.min(remaining-capacity,(wait.remaining_jobs||[])
  .filter(job=>job.state==='CREATED'||job.state==='QUEUED').length);
 return {capacity,queued,executing:remaining-capacity-queued};
}

// Only suppress a read if the authoritative event matches an already displayed
// segment exactly. A missing first item, sequence gap or old server needs a read.
export function coversTextDelta(items,overlays,turnId,value){
 const {item_id:id,sequence_start:start,sequence_end:end,text}=value||{};
 if(!id||!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start<1||end<start||typeof text!=='string')return false;
 const item=items.find(row=>row.id===id&&row.turn_id===turnId&&row.type==='agent_message');
 if(!item)return false;
 const committed=item.payload?._runtime_sequence;
 if(!Number.isSafeInteger(committed))return false;
 if(committed>=end)return true;
 const parts=overlays.get('item:'+id);
 if(!parts||start!==committed+1||end-start>=parts.size||!(item.payload._live_sequence>=end))return false;
 let offset=0;
 for(let n=start;n<=end;n++){
  const part=parts.get(n);
  if(typeof part!=='string'||!text.startsWith(part,offset))return false;
  offset+=part.length;
 }
 return offset===text.length;
}
