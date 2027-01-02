import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {api,apiUrl,confirmJobGroupDraft,rejectJobGroupDraft} from './api';
import './reference-catalog.css';

const kinds={blueprint:'视频模板',character:'角色',squad:'小队',style:'画风',preset:'剪辑预设',subtitle:'字幕',sound:'声音'};

function ImportMember({item,member,index,threadId,turnId,unavailable}){
 const [busy,setBusy]=useState(false),[draft,setDraft]=useState(null),[notice,setNotice]=useState('');
 const [preview,setPreview]=useState(null);
 const download=useRef(null);
 useEffect(()=>()=>{download.current?.abort();if(preview)URL.revokeObjectURL(preview)},[preview]);
 async function act(action){
  if(busy)return;
  setBusy(true);setNotice('');
  try{
   if(action==='preview'){
    const controller=new AbortController();
    download.current=controller;
    const response=await fetch(apiUrl('threads/'+encodeURIComponent(threadId)+'/references/preview'),{
     method:'POST',cache:'no-store',headers:{'Content-Type':'application/json'},signal:controller.signal,
     body:JSON.stringify({snapshot_id:item.snapshot_id,item_id:item.item_id,version:item.version,member_id:member.id})});
    if(!response.ok||response.headers.get('content-type')!=='image/jpeg')throw {status:response.status};
    const blob=await response.blob();
    if(!controller.signal.aborted)setPreview(URL.createObjectURL(blob));
   }else if(action==='prepare'){
    const payload={snapshot_id:item.snapshot_id,item_id:item.item_id,version:item.version,member_id:member.id,turn_id:turnId};
    const result=await api('threads/'+encodeURIComponent(threadId)+'/references/import',{method:'POST',body:JSON.stringify(payload)});
    if(result.draft.state==='AWAITING_CONFIRMATION')setDraft(result.draft);
    else setNotice('该请求已处理，请查看任务记录。');
   }else if(action==='confirm'){
    await confirmJobGroupDraft(draft.id,draft.request_digest);
    setDraft(null);setNotice('导入任务已提交。');
   }else{
    await rejectJobGroupDraft(draft.id);setDraft(null);setNotice('已取消。');
   }
  }catch(e){
   if(e.status===401||e.status===404){unavailable();return}
   setNotice(e.code?.startsWith('reference_')?e.message:e.status===409?'素材或任务已变化，请刷新后核对。':'请求未确认，请检查任务记录。');
  }finally{setBusy(false)}
 }
 return <article>
  <small>素材 {index+1}{member.label?' · '+member.label:''} · {member.format.toUpperCase()} · {Math.ceil(member.size/1024)} KiB</small>
  {member.preview&&(preview?<img src={preview} alt={member.label||item.title}/>:
   <button disabled={busy} onClick={()=>act('preview')}>预览图片</button>)}
  {turnId&&(draft?<><button disabled={busy} onClick={()=>act('confirm')}>确认导入</button>
   <button disabled={busy} onClick={()=>act('cancel')}>取消导入</button></>:
   <button disabled={busy} onClick={()=>act('prepare')}>导入项目</button>)}
  {notice&&<p role="status">{notice}</p>}
 </article>
}

function Detail({item,back,threadId,turnId,unavailable}){
 return <>
  <button type="button" onClick={back}>返回目录</button>
  <h3>{item.title}</h3>
  <p>{[kinds[item.kind],'v'+item.version,item.aspect,item.sound].filter(Boolean).join(' · ')}</p>
  {item.traits?.length>0&&<p>{item.traits.join(' · ')}</p>}
  {item.appearances.length>0&&<p>造型：{item.appearances.join('、')}</p>}
  {item.slots.length>0&&<p>槽位：{item.slots.map(s=>s.role_name||s.slot_id).join('、')}</p>}
  {item.variants.map((v,i)=><article key={i}>
   <b>{v.title||v.id}</b>
   <small>{v.segments} 段{v.duration_ms!=null?' · '+v.duration_ms/1000+' 秒':''}</small>
   {v.shots?.length>0&&<details><summary>查看分镜</summary>
    {v.shots.map((shot,pos)=>{
     const idx=item.media.findIndex(m=>m.id===shot.media_id);
     return <p key={pos}>{pos+1}. {shot.title||shot.id}{shot.duration_ms!=null?' · '+shot.duration_ms/1000+' 秒':''}
      {idx>=0?' · 素材 '+(idx+1):''}</p>
    })}
    {v.shots.length<v.segments&&<small>仅显示前 {v.shots.length} 段</small>}
   </details>}
  </article>)}
  <p>媒体文件 · {item.media_count} 个</p>
  {item.media.map((m,i)=><ImportMember key={m.id} member={m} index={i} item={item}
   threadId={threadId} turnId={turnId} unavailable={unavailable}/>)}
 </>;
}

export default function ReferenceCatalog({threadId,turnId,close,unavailable}){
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
  api('threads/'+encodeURIComponent(threadId)+'/references/'+(page.selection?'resolve':'search'),{
   method:'POST',signal:controller.signal,cache:'no-store',
   body:JSON.stringify(page.selection||{query:page.query,types:page.kind?[page.kind]:Object.keys(kinds),cursor:page.cursor,limit:10})
  }).then(result=>{
   if(!controller.signal.aborted)setData(result);
  }).catch(e=>{
   if(controller.signal.aborted)return;
   if(e.status===404||e.status===401){unavailable();return}
   setError(e.code?.startsWith('reference_')?e.message:e.status===409?'目录已更新，请重新搜索。':'素材检索暂时不可用，请稍后重试。');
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
   {error?<p role="alert">{error}</p>:!data?<p>正在检索…</p>:page.selection?<Detail item={data} threadId={threadId} turnId={turnId} unavailable={unavailable} back={()=>change({...page,selection:null})}/>:!data.items.length?<p>没有找到匹配素材</p>:
    data.items.map(item=><article key={item.item_id}>
     <b>{item.title}</b><small>{kinds[item.kind]} · v{item.version}{item.missing_members>0?' · 缺少 '+item.missing_members+' 个关联角色':''}</small>
     <button type="button" onClick={()=>change({...page,selection:{snapshot_id:data.snapshot_id,
      item_id:item.item_id,version:item.version}})}>查看详情</button>
    </article>)}
   {data?.next_cursor&&<button type="button" onClick={()=>change({...page,cursor:data.next_cursor})}>下一页</button>}
  </section>
 </dialog>,document.body);
}
