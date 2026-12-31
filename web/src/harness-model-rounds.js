import {formatDuration,timestamp} from './activity-time';

const terminalStatuses=new Set(['completed','failed','interrupted']);
const tokenFields=['ordinary_input_tokens','cache_read_input_tokens','cache_write_input_tokens','output_tokens'];

const nonNegative=value=>Number.isFinite(Number(value))&&Number(value)>=0?Number(value):0;

export function modelRoundTokenTotal(round={}){
 return tokenFields.reduce((total,field)=>total+nonNegative(round[field]),0);
}

export function modelCharacterTotals(items=[]){
 return (Array.isArray(items)?items:[]).reduce((totals,item)=>{
  const payload=item?.payload||{};
  if(!payload.model_request_id||payload.job_id)return totals;
  const output=nonNegative(payload.output_characters),response=Math.max(output,
   nonNegative(payload.response_characters));
  totals.output=Math.max(totals.output,nonNegative(payload._prior_output_characters))+output;
  totals.response=Math.max(totals.response,nonNegative(payload._prior_response_characters))+response;
  return totals;
 },{output:0,response:0});
}

// Live counters can arrive before the durable phase changes from waiting.
export function turnOutputProgress(items,turnId){
 const rows=items.filter(item=>item.turn_id===turnId&&item.payload?.model_request_id&&!item.payload.job_id);
 const current=rows.at(-1);
 const streaming=current?.status==='in_progress'&&
  (nonNegative(current.payload.response_characters)>0||nonNegative(current.payload.output_characters)>0);
 const {output,response}=modelCharacterTotals(rows);
 return {count:output,response:Math.max(response,output),streaming};
}

export function modelRoundDuration(round={},now=Date.now()){
 const stored=nonNegative(round.duration_ms);
 if(terminalStatuses.has(round.status))return stored;
 const started=timestamp(round.started_at);
 return Number.isFinite(started)?Math.max(stored,now-started):stored;
}

export function modelRoundPhaseLabel(round={}){
 if(round.status==='failed')return '失败';
 if(round.status==='interrupted')return '已中断';
 if(round.status==='completed'||round.phase==='completed')return '已完成';
 if(round.phase==='streaming')return '正在生成';
 return '等待响应';
}

export function indexModelActivityRounds(items=[]){
 const counters=new Map(),result=new Map();
 for(const item of Array.isArray(items)?items:[]){
  if(!item?.payload?.model_request_id)continue;
  const key=String(item.payload.job_id||''),index=(counters.get(key)||0)+1;
  counters.set(key,index);result.set(item.id,{index,scope:key?'子任务':'主任务'});
 }
 return result;
}

export function modelActivityTitle(item={},round={}){
 if(!item?.payload?.model_request_id)return '';
 const model=item.payload.model||'模型',prefix=`${round.scope||'主任务'} · 第 ${round.index||1} 轮 · `;
 if(item.status==='failed')return `${prefix}${model} 请求失败`;
 if(item.status==='interrupted')return `${prefix}${model} 请求已结束`;
 if(item.status==='completed'||item.payload.phase==='completed')return `${prefix}${model} 响应完成`;
 if(item.payload.phase==='streaming')return `${prefix}${model} 正在输出`;
 return `${prefix}等待 ${model} 响应`;
}

export function modelRoundSummary(rounds=[],now=Date.now()){
 const values=Array.isArray(rounds)?rounds:[];
 const completed=values.filter(round=>round.status==='completed').length;
 const failed=values.filter(round=>round.status==='failed').length;
 const interrupted=values.filter(round=>round.status==='interrupted').length;
 const active=[...values].reverse().find(round=>!terminalStatuses.has(round.status));
 const activeDurationMs=active?modelRoundDuration(active,now):0;
 const parts=[];
 if(!values.length)return {total:0,completed:0,failed:0,interrupted:0,activeIndex:0,
  activePhase:'',activeDurationMs:0,label:'暂无模型轮次'};
 if(completed)parts.push(`${completed} 轮已完成`);
 if(failed)parts.push(`${failed} 轮失败`);
 if(interrupted)parts.push(`${interrupted} 轮已中断`);
 if(active)parts.push(`第 ${active.index} 轮${modelRoundPhaseLabel(active)}`,formatDuration(activeDurationMs));
 return {total:values.length,completed,failed,interrupted,activeIndex:active?.index||0,
  activePhase:active?.phase||'',activeDurationMs,label:parts.join(' · ')};
}
