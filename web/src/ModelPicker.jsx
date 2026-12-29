import {memo,useEffect,useId,useRef,useState} from 'react';
import {Check,ChevronDown,RefreshCw,Search,X} from 'lucide-react';
import {modelHealthLabel} from './model-choice';
import './model-picker.css';

const normalize=value=>String(value||'').toLowerCase().replace(/[\s_.-]/g,'');

function ModelPicker({harness,models,value,disabled,onChoose,refresh}){
 const dialog=useRef(null),search=useRef(null),list=useRef(null);
 const id=useId(),[query,setQuery]=useState(''),[cursor,setCursor]=useState('');
 const [status,setStatus]=useState('');
 const current=models.find(m=>m.id===value);
 const needle=normalize(query);
 const results=models.filter(m=>normalize(m.id).includes(needle)||normalize(m.label).includes(needle))
  .sort((a,b)=>Number(a.available===false)-Number(b.available===false));
 const enabled=results.filter(m=>m.available!==false);
 const active=enabled.find(m=>m.id===cursor)||enabled[0];
 const updated=Date.parse(harness?.inventory?.last_success_at);
 useEffect(()=>{dialog.current?.close()},[disabled,harness?.id,value]);
 useEffect(()=>{
  if(dialog.current?.open)list.current?.querySelector('[data-active=true]')?.scrollIntoView({block:'nearest'});
 },[cursor,query]);
 function open(){
  setQuery('');setCursor('');setStatus('');
  dialog.current.showModal();
  search.current.focus();
  list.current.scrollTop=0;
 }
 function choose(item){
  if(!item||disabled||item.available===false)return;
  dialog.current.close();
  if(item.id!==value)onChoose(item.id);
 }
 function navigate(event){
  if(event.nativeEvent.isComposing)return;
  if(event.key==='Enter'){
   event.preventDefault();choose(active);
  }else if(['ArrowDown','ArrowUp'].includes(event.key)&&enabled.length){
   event.preventDefault();
   const next=enabled.indexOf(active)+(event.key==='ArrowDown'?1:-1);
   setCursor(enabled[(next+enabled.length)%enabled.length].id);
  }
 }
 async function reload(){
  setStatus('刷新中');
  setStatus(await refresh(true)?'目录已刷新':'刷新未完成，保留上次列表');
 }
 return <>
  <button type="button" className="model-trigger" aria-label="模型" aria-haspopup="dialog"
   aria-describedby={id+'-selected'} title={value} data-model={value} disabled={disabled} onClick={open}>
   <strong id={id+'-selected'}>{current?.label||value||'选择模型'}</strong><ChevronDown size={14}/>
  </button>
  <dialog className="model-picker" ref={dialog} aria-label="选择模型" onClick={e=>{if(e.target===e.currentTarget)e.currentTarget.close()}}>
   <div className="mp-panel">
    <div className="mp-head"><b>{harness?.label} 模型</b><small>{models.length} 个</small>
     <button type="button" aria-label="关闭选择器" onClick={()=>dialog.current.close()}><X size={17}/></button>
    </div>
    <div className="mp-search"><Search size={16}/>
     <input ref={search} type="search" role="combobox" aria-label="搜索模型" aria-expanded="true"
      aria-controls={id} aria-activedescendant={active?id+results.indexOf(active):undefined}
      placeholder="搜索名称或模型 ID" value={query} onKeyDown={navigate}
      onChange={e=>{setQuery(e.target.value);setCursor('')}}/>
    </div>
    <div className="mp-list" role="listbox" aria-label="可选模型" id={id} ref={list}>
     {results.map((m,i)=><button key={m.id} type="button" role="option" id={id+i} tabIndex={-1}
      aria-selected={m.id===value} data-active={m===active} data-model={m.id} disabled={m.available===false}
      onClick={()=>choose(m)}>
      <div><b>{m.label}</b><small>{m.id}</small></div>
      {m.id===harness?.default_model&&<em>默认</em>}
      {modelHealthLabel(m)&&<small>{modelHealthLabel(m)}</small>}
      {m.id===value&&<Check size={17}/>}
     </button>)}
     {!results.length&&<p>未找到匹配模型，请检查名称或刷新目录。</p>}
    </div>
    <div className="mp-foot"><small role="status">{status||(harness?.inventory?.stale?'目录可能已过期':Number.isFinite(updated)?'目录更新于 '+new Date(updated).toLocaleTimeString():'当前模型目录')}</small>
     <button type="button" onClick={reload} disabled={status==='刷新中'}><RefreshCw size={13}/>刷新目录</button>
    </div>
   </div>
  </dialog>
 </>;
}

export default memo(ModelPicker);
