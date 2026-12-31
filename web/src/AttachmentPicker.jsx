import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {Paperclip,Files,Images,FileArchive,X,ChevronDown} from 'lucide-react';
import './attachment-picker.css';

export default function AttachmentPicker({task=false,limits,files,disabled,onFiles}){
 const picker=useRef(null),dialog=useRef(null);
 const [error,setError]=useState(''),[reading,setReading]=useState(false);
 const [batch,setBatch]=useState(null);
 const count=files.length;
 const full=count>=limits.count;
 function open(){
  setError('');setBatch(null);if(dialog.current.showModal)dialog.current.showModal();else picker.current.click();
 }
 function select(event){
  const selected=Array.from(event.target.files||[]);
  event.target.value='';
  if(!selected.length)return;
  dialog.current.close?.();onFiles(selected);
 }
 async function unzip(event){
  const file=event.target.files?.[0];event.target.value='';
  if(!file)return;
  setReading(true);setError('');setBatch(null);
  try{
   const {readBundle}=await import('./attachment-zip');
   setBatch(await readBundle(file,limits.count-count,limits.bytes-files.reduce((s,e)=>s+e.file.size,0)));
  }catch(e){setError(e.message||'压缩包读取失败，请改用文件多选。')}
  finally{setReading(false)}
 }
 const label=full?'已达上限':count?'继续添加':task?'添加附件':'添加文件';
 return <>
  <div className={task?'task-file batch-picker':'batch-picker'}>
   <button type="button" className="attach-button" disabled={disabled||full}
    title={`支持混选，最多 ${limits.count} 个文件`} aria-label={label}
    onClick={()=>matchMedia('(pointer: coarse), (max-width:820px)').matches||/MicroMessenger/i.test(navigator.userAgent)?open():picker.current.click()}>
    <Paperclip size={16}/><span>{label}</span>
   </button>
   <input hidden multiple type="file" ref={picker} onChange={select} disabled={disabled||full}/>
   <button type="button" className="batch-more" aria-label="批量添加附件" disabled={disabled||full} onClick={open}><ChevronDown size={14}/></button>
  </div>
  {createPortal(<dialog className="batch-dialog" ref={dialog} onClose={()=>setBatch(null)} aria-label="批量添加附件"
   onClick={e=>{if(e.target===e.currentTarget)dialog.current.close()}}>
   <section>
    <header><b>添加附件</b><button type="button" aria-label="关闭附件选择" onClick={()=>dialog.current.close()}><X size={18}/></button></header>
    <p>已选 {count} / {limits.count} 个 · 合计上限 {Math.round(limits.bytes/1048576)} MB</p>
    <label><Files size={20}/>文件多选<small>可混选文档、音频、视频和图片</small>
     <input type="file" multiple onChange={select} disabled={disabled||reading||full}/></label>
    <label><Images size={20}/>相册多选<small>选择多张照片</small>
     <input type="file" accept="image/*" multiple onChange={select} disabled={disabled||reading||full}/></label>
    <label><FileArchive size={20}/>{reading?'正在读取…':'从 ZIP 批量导入'}<small>在本机拆分，确认后逐个添加</small>
     <input type="file" accept=".zip,application/zip" disabled={disabled||reading||full} onChange={unzip}/></label>
    {batch&&<><ul>{batch.map((f,i)=><li key={i}>{f.name}</li>)}</ul><button type="button" className="batch-confirm"
      disabled={disabled||reading} onClick={()=>{dialog.current.close();onFiles(batch);setBatch(null)}}>添加这 {batch.length} 个文件</button></>}
    {error&&<p role="alert">{error}</p>}
    <p>如果微信只能单选，可用 ZIP 一次导入，或点“继续添加”保留已选文件。</p>
   </section>
  </dialog>,document.body)}
 </>;
}

export function AttachmentRejection({failure,onDiscard}){
 const dialog=useRef(null);
 useEffect(()=>{dialog.current?.showModal?.()},[failure]);
 if(!failure)return null;
 return <>
  {createPortal(<dialog ref={dialog} className="batch-dialog" aria-label="本批附件未添加">
   <section>
    <header>本批 {failure.count} 个附件均未添加</header>
    <p>{failure.reason}</p>
    <p>已保留原草稿。请重新选择附件，或在草稿中选择忽略本批。</p>
    <button type="button" className="batch-confirm" onClick={()=>dialog.current.close()}>返回草稿</button>
   </section>
  </dialog>,document.body)}
  <div className="batch-rejected" role="alert">
   <span>本批 {failure.count} 个附件未添加。{failure.reason}</span>
   <button type="button" onClick={onDiscard}>忽略本批</button>
  </div>
 </>;
}
