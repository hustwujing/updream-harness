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
 let total=0,failed=0,failedTime=0,timed=0,repeats=0,same=0,unchanged=0,tracked=0;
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
  const repeat=payload.tool_repeated===true;
  if(typeof payload.tool_repeated==='boolean')tracked++;
  if(repeat)same++;
  const identical=Number.isInteger(payload.tool_unchanged_repeats)&&payload.tool_unchanged_repeats>0;
  if(identical)unchanged++;
  rows.push({activity,name,status,duration,repeat,identical,errors:payload.tool_consecutive_errors});
 }
 return {rows,total,failed,failedTime,timed,repeats,same,unchanged,tracked};
}

export default function ToolTimeline({activities}){
 const [open,setOpen]=useState(false),[failuresOnly,setFailuresOnly]=useState(false),[limit,setLimit]=useState(20);
 const {rows,total,failed,failedTime,timed,repeats,same,unchanged,tracked}=toolSummary(activities);
 if(!rows.length)return null;
 const latest=rows[rows.length-1];
 const stagnant=latest.errors>=3||latest.activity.payload?.tool_unchanged_repeats>=2;
 const shown=failuresOnly?rows.filter(row=>row.status==='failed'):rows;
 return <details className="tool-chain" onToggle={e=>setOpen(e.currentTarget.open)}>
  <summary>工具调用 · {rows.length} 次{failed>0&&<b> · {failed} 次失败</b>}{repeats>0&&<b> · {repeats} 次重复失败</b>}{stagnant&&<b> · 建议检查进展</b>}</summary>
  {stagnant&&<p className="usage-hint" role="status">连续失败或多次返回相同内容。建议核对输入和已有结果，避免重复提交。</p>}
  {open&&<>
   {tracked>0&&<p>可比记录 {tracked} 次 · 相同命令 {same} 次 · 输出相同 {unchanged} 次（两分钟内）</p>}
   <p>已加载的记录 · {timed} 次有计时{timed>0&&<> · 累计 {elapsed(total)} · 失败占用 {elapsed(failedTime)}</>}</p>
   <p>并行调用分别计时，累计时长可能超过本轮用时。</p>
   {failed>0&&<label><input type="checkbox" checked={failuresOnly} onChange={e=>{setFailuresOnly(e.target.checked);setLimit(20)}}/> 只看失败</label>}
   <ol>{shown.slice(-limit).map(({activity,name,duration,status,repeat,identical},index)=>
    <li key={activity.id||activity.sequence||index} data-status={status}>
     <div><strong>{name}</strong><span>{labels[status]||'未确认'}</span><time>{elapsed(duration)}</time></div>
     {repeat&&<small>{identical?'同一命令且输出相同':'重复命令'}</small>}
     {status==='failed'&&<small>{failureDetail(activity).reason}</small>}
    </li>)}</ol>
   {shown.length>limit&&<button type="button" onClick={()=>setLimit(limit+20)}>查看更早的调用</button>}
  </>}
 </details>;
}
