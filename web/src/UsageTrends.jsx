import React,{useMemo} from 'react';
import {modelRoundTokenTotal} from './harness-model-rounds';
import './usage-trends.css';

const number=n=>n.toLocaleString('zh-CN');
const signedDelta=(a,b)=>(a>b?'+':'')+number(a-b);
const nonnegative=n=>Number.isFinite(n)&&n>0?n:0;

export function summarizeUsage(nodes){
 const turns=new Map();
 for(const node of nodes){
  if(!node.turn_id||!(node.type==='primary_harness'||(node.type==='job'&&node.harness_view)))continue;
  if(!turns.has(node.turn_id))turns.set(node.turn_id,{id:node.turn_id,main:0,child:0,cache:0,input:0,
    requests:0,failed:0,first:0,peak:0,total:0,children:0,partial:false,at:0,
    ordinary:0,written:0,output:0,failedTokens:0,childFirst:0,growth:0,growthAt:0,
    growthScope:'',drops:0,missing:0});
  const turn=turns.get(node.turn_id),primary=node.type==='primary_harness';
  const usage=node.token_usage||{},amount=modelRoundTokenTotal(usage);
  if(primary){
   turn.main+=amount;
   turn.at=Date.parse(node.started_at)||0;
  }else{
   turn.children++;
   turn.child+=amount;
  }
  turn.total+=amount;
  turn.partial||=Boolean(node.token_usage_truncated||node.model_rounds_truncated);
  turn.cache+=nonnegative(usage.cache_read_input_tokens);
  turn.input+=Math.max(0,amount-nonnegative(usage.output_tokens));
  turn.ordinary+=nonnegative(usage.ordinary_input_tokens);
  turn.written+=nonnegative(usage.cache_write_input_tokens);
  turn.output+=nonnegative(usage.output_tokens);
  let previous=0,position=0;
  for(const round of node.model_rounds||[]){
   position++;
   turn.requests++;
   if(round.status==='failed'){
    turn.failed++;turn.failedTokens+=modelRoundTokenTotal(round);
   }
   const input=Math.max(0,modelRoundTokenTotal(round)-nonnegative(round.output_tokens));
   if(primary&&!turn.first&&input)turn.first=input;
   if(!primary&&position===1)turn.childFirst+=input;
   if(!input&&['completed','failed','interrupted'].includes(round.status))turn.missing++;
   if(previous&&input){
    if(input-previous>turn.growth){
     turn.growth=input-previous;turn.growthAt=position;turn.growthScope=primary?'主任务':'子任务';
    }
    if(previous>=10000&&input<previous*.6)turn.drops++;
   }
   previous=input;
   turn.peak=Math.max(turn.peak,input);
  }
 }
 return [...turns.values()].sort((a,b)=>a.at-b.at);
}

export function usageHints(turn){
 const facts=[];
 if(turn.total>=1000000)facts.push('累计用量达到百万，包含多次请求和缓存读取。');
 if(turn.child>turn.main)facts.push('子任务用量较高，可先检查各子任务的执行记录。');
 if(turn.first>=50000)facts.push('首个有用量记录的主请求已带入较长上下文。');
 if(turn.failed)facts.push('有 '+turn.failed+' 次模型请求失败，请对照执行阶段核查恢复情况。');
 if(turn.growth>=16000)facts.push('单次输入增长较大，建议核对上一轮的文件读取和工具输出。');
 if(turn.drops)facts.push('输入量明显下降 '+turn.drops+' 次。若任务发生偏离，请核对最近纠正、文件路径和待处理操作。');
 return facts;
}

export default function UsageTrends({nodes,turnId,partial=false}){
 const turns=useMemo(()=>summarizeUsage(nodes),[nodes]);
 const current=turns.find(row=>row.id===turnId);
 if(!current||!current.total)return null;
 const index=turns.indexOf(current);
 const recent=turns.slice(Math.max(0,index-7),index+1);
 const peak=Math.max(1,...recent.map(row=>row.total));
 const hints=usageHints(current);
 return <details className="usage-trends" open={current.total>=1000000||undefined}>
  <summary>轮次用量趋势 · {number(current.total)} Token</summary>
  <div className="usage-inner">
   <div className="usage-key"><span>主执行 {number(current.main)}</span><span>子任务 {number(current.child)}</span></div>
   <ol aria-label="最近轮次累计用量">{recent.map((row,i)=><li key={row.id}>
    <span>{i===recent.length-1?'本轮':'前'+(recent.length-i-1)+'轮'}</span>
    <div aria-label={'主执行 '+row.main+'，子任务 '+row.child}>
     <i style={{width:(100*row.main/peak)+'%'}}/><i style={{width:(100*row.child/peak)+'%'}}/>
    </div><b>{row.total?number(row.total):'—'}</b>
   </li>)}</ol>
   <p>模型请求 {current.requests} 次 · 子任务 {current.children} 个</p>
   <p>单次输入峰值 {current.peak?number(current.peak):'—'} · 缓存读取占输入 {current.input?(100*current.cache/current.input).toFixed(1)+'%':'—'}</p>
   <div className="usage-ledger">
    <span>普通输入<b>{number(current.ordinary)}</b></span><span>缓存读取<b>{number(current.cache)}</b></span>
    <span>缓存写入<b>{number(current.written)}</b></span><span>模型输出<b>{number(current.output)}</b></span>
   </div>
   {current.growth>0&&<p>最大输入增量 +{number(current.growth)} · {current.growthScope}第 {current.growthAt} 次请求（同一执行内比较）</p>}
   {current.childFirst>0&&<p>子任务首请求输入合计 {number(current.childFirst)}，已含在子任务用量中。</p>}
   {current.failed>0&&<p>失败请求已记录 {number(current.failedTokens)} Token，计入本轮总量。</p>}
   {current.missing>0&&<p>有 {current.missing} 次已结束请求缺少有效输入计数。</p>}
   {index>0&&<p>与前一轮相比，普通输入 {signedDelta(current.ordinary,turns[index-1].ordinary)}，模型请求 {signedDelta(current.requests,turns[index-1].requests)} 次。</p>}
   {hints.map(text=><p key={text} className="usage-hint">{text}</p>)}
   <small>{partial||recent.some(r=>r.partial)?'部分数据 · ':''}仅统计已加载的轮次和回执，非实际费用。</small>
  </div>
 </details>;
}
