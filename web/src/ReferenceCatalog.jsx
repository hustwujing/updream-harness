import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {api} from './api';
import './reference-catalog.css';

const kinds={blueprint:'视频模板',character:'角色',squad:'小队'};

export default function ReferenceCatalog({threadId,close,unavailable}){
 const dialog=useRef(null),pending=useRef(null);
 const [query,setQuery]=useState(''),[kind,setKind]=useState('');
 const [data,setData]=useState(null),[error,setError]=useState('');
 const [page,setPage]=useState({query:'',kind:'',cursor:null});
 useEffect(()=>{
  const node=dialog.current;
  node.showModal();
  return ()=>node.close();
 },[]);
 useEffect(()=>{
  const controller=new AbortController();
  pending.current=controller;
  setData(null);setError('');
  api('threads/'+encodeURIComponent(threadId)+'/references/search',{
   method:'POST',signal:controller.signal,cache:'no-store',
   body:JSON.stringify({query:page.query,types:page.kind?[page.kind]:Object.keys(kinds),cursor:page.cursor,limit:10})
  }).then(result=>{
   if(!controller.signal.aborted)setData(result);
  }).catch(e=>{
   if(controller.signal.aborted)return;
   if(e.status===404||e.status===401){unavailable();return}
   setError(e.status===409?'目录已更新，请重新搜索。':'素材检索暂时不可用，请稍后重试。');
  });
  return ()=>controller.abort();
 },[page,threadId,unavailable]);
 const change=next=>{pending.current?.abort();setData(null);setError('');setPage(next)};
 return createPortal(<dialog className="reference-catalog" ref={dialog} onCancel={close} aria-label="素材目录">
  <header><strong>素材库</strong><button type="button" onClick={close}>关闭</button></header>
  <form onSubmit={event=>{event.preventDefault();change({query:query.trim(),kind,cursor:null})}}>
   <select value={kind} onChange={e=>setKind(e.target.value)} aria-label="素材分类">
    <option value="">全部</option>{Object.entries(kinds).map(([key,label])=><option key={key} value={key}>{label}</option>)}
   </select>
   <input type="search" maxLength={200} aria-label="搜索素材" placeholder="名称或别名" value={query} onChange={e=>setQuery(e.target.value)}/>
   <button>搜索</button>
  </form>
  <section aria-live="polite">
   {error?<p role="alert">{error}</p>:!data?<p>正在检索…</p>:!data.items.length?<p>没有找到匹配素材</p>:
    data.items.map(item=><article key={item.item_id}>
     <b>{item.title}</b><small>{kinds[item.kind]} · v{item.version}{item.missing_members>0?' · 缺少 '+item.missing_members+' 个关联角色':''}</small>
    </article>)}
   {data?.next_cursor&&<button type="button" onClick={()=>change({...page,cursor:data.next_cursor})}>下一页</button>}
  </section>
 </dialog>,document.body);
}
