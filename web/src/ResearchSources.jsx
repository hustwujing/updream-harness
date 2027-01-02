import React,{useEffect,useRef,useState,useSyncExternalStore} from 'react';
import {ChevronRight,ExternalLink,Link2,Plus} from 'lucide-react';
import {api} from './api';
import {appendReference,readSourceResult,referenceLine} from './research-sources';
import './research-sources.css';

function CandidateList({draft,items}){
 const {text}=useSyncExternalStore(draft.subscribe,draft.read);
 const lines=new Set(text.split('\n'));
 return <>
  <p>仅列出检索引用。未获取视频流或原图，也未验证使用权限。</p>
  <ol>{items.map(item=>{
   const selected=lines.has(referenceLine(item));
   return <li key={item.url}>
    <a href={item.url} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">
     <span><b dir="auto">{item.title}</b><small>{item.label} · {item.host}</small></span>
     <ExternalLink size={14} aria-label="新窗口打开来源"/>
    </a>
    <button type="button" disabled={selected} onClick={()=>appendReference(draft,item)}>
     {!selected&&<Plus size={13} aria-hidden/>}{selected?'已加入草稿':'加入草稿'}
    </button>
   </li>;
  })}</ol>
 </>;
}

export default function ResearchSources({binding,draft}){
 const [result,setResult]=useState(null);
 const request=useRef(null);
 function stop(){
  request.current?.abort();
  request.current=null;
 }
 useEffect(()=>stop,[]);
 async function load(){
  if(request.current)return;
  const controller=new AbortController();
  request.current=controller;
  setResult({state:'loading'});
  try{
   const value=await api('job-groups/'+binding.id,{signal:controller.signal,cache:'no-store'});
   if(!controller.signal.aborted)setResult(readSourceResult(binding,value));
  }catch{
   if(!controller.signal.aborted)setResult({state:'unavailable'});
  }finally{
   if(request.current===controller)request.current=null;
  }
 }
 function toggle(event){
  if(event.currentTarget.open){if(result?.state!=='ready')void load()}
  else{stop();if(result?.state!=='ready')setResult(null)}
 }
 return <details className="research-sources" onToggle={toggle}>
  <summary>
   <Link2 size={16} aria-hidden/><span>{binding.name} · 查看来源</span>
   {result?.state==='ready'&&<small>{result.items.length} 条</small>}<ChevronRight size={15} aria-hidden/>
  </summary>
  {result?.state==='loading'&&<p role="status">正在读取来源…</p>}
  {['unavailable','pending'].includes(result?.state)&&<p role="status">
   {result.state==='pending'?'检索还未完成。':'读取检索记录失败，可重新读取原任务。'}
   <button type="button" onClick={load}>重新读取</button>
  </p>}
  {result?.state==='cancelled'&&<p role="status">检索已取消。</p>}
  {['failed','unknown'].includes(result?.state)&&<p role="status">
   {result.message}{result.reference&&<small> 排查编号：{result.reference}</small>}
   {result.state==='unknown'&&<button type="button" onClick={load}>查看原任务</button>}
  </p>}
  {result?.state==='ready'&&(result.items.length?<CandidateList draft={draft} items={result.items}/>:<p>这次检索没有命中。</p>)}
 </details>;
}
