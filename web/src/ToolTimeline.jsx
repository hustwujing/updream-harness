import React,{useState} from 'react';
import registry from './tool-contracts.json';
import {failureDetail} from './ToolFailure';

const names=new Set(registry.tools);
const labels={failed:'失败',completed:'完成',interrupted:'中断',in_progress:'执行中'};
function elapsed(value){
 return value==null?'—':value<1000?Math.round(value)+' ms':(value/1000).toFixed(1)+' 秒';
}

export function toolSummary(activities){
 const rows=[];
 let total=0,failed=0,failedTime=0,timed=0,repeats=0;
 for(const activity of activities){
  if((activity.kind||activity.type)!=='tool')continue;
  const payload=activity.payload||{};
  const status=Object.hasOwn(labels,activity.status)?activity.status:'unknown';
  const ms=payload.tool_duration_ms;
  const duration=Number.isFinite(ms)&&ms>=0?ms:null;
  const name=names.has(payload.tool_operation)?'sandbox-'+payload.tool_operation:'原生工具';
  if(duration!==null){total+=duration;timed++}
  if(status==='failed'){
   failed++;failedTime+=duration??0;
   if([payload.tool_failure_streak,payload.tool_recent_failures].some(n=>Number.isInteger(n)&&n>1))repeats++;
  }
  rows.push({activity,name,status,duration});
 }
 return {rows,total,failed,failedTime,timed,repeats};
}

export default function ToolTimeline({activities}){
 const [open,setOpen]=useState(false),[failuresOnly,setFailuresOnly]=useState(false),[limit,setLimit]=useState(20);
 const {rows,total,failed,failedTime,timed,repeats}=toolSummary(activities);
 if(!rows.length)return null;
 const shown=failuresOnly?rows.filter(row=>row.status==='failed'):rows;
 return <details className="tool-chain" onToggle={e=>setOpen(e.currentTarget.open)}>
  <summary>工具调用 · {rows.length} 次{failed>0&&<b> · {failed} 次失败</b>}{repeats>0&&<b> · {repeats} 次重复失败</b>}</summary>
  {open&&<>
   <p>已加载的记录 · {timed} 次有计时{timed>0&&<> · 累计 {elapsed(total)} · 失败占用 {elapsed(failedTime)}</>}</p>
   <p>并行调用分别计时，累计时长可能超过本轮用时。</p>
   {failed>0&&<label><input type="checkbox" checked={failuresOnly} onChange={e=>{setFailuresOnly(e.target.checked);setLimit(20)}}/> 只看失败</label>}
   <ol>{shown.slice(-limit).map(({activity,name,duration,status},index)=>
    <li key={activity.id||activity.sequence||index} data-status={status}>
     <div><strong>{name}</strong><span>{labels[status]||'未确认'}</span><time>{elapsed(duration)}</time></div>
     {status==='failed'&&<small>{failureDetail(activity).reason}</small>}
    </li>)}</ol>
   {shown.length>limit&&<button type="button" onClick={()=>setLimit(limit+20)}>查看更早的调用</button>}
  </>}
 </details>;
}
