import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {ArrowUpRight,Clapperboard,Paperclip,X} from 'lucide-react';
import examples from './van-gogh-examples.json';
import {exampleMediaUrl,examplePosterUrl} from './example-media';
import './van-gogh-examples.css';

const directions=[...new Set(examples.map(row=>row.group))];
const featured=[
 ['13',['left.png','right.png']],
 ['05',['earth.jpg']],
 ['37',['ends.mp4']]
];

function Preview({file}){
 const [failed,setFailed]=useState(false);
 const props={src:exampleMediaUrl(file),onError:()=>setFailed(true)};
 if(failed)return <span role="status">预览暂不可用</span>;
 if(file.endsWith('.mp3'))return <audio {...props} controls preload="none" aria-label={file}/>;
 if(file.endsWith('.mp4'))return <video {...props} controls preload="none" playsInline
   poster={examplePosterUrl(file)} aria-label={file}/>;
 return <img {...props} alt={file}/>;
}

function Materials({example}){
 const [selected,select]=useState(example.files[0]);
 const files=example.demo?[...example.files,example.demo]:example.files;
 if(!files.length)return <small>无需添加附件</small>;
 return <section className="vg-materials" aria-label="素材预览">
  <div className="vg-tabs">{files.map(file=><button type="button" key={file} aria-pressed={file===selected}
   onClick={()=>select(file)}>{file===example.demo?'效果参考':file}</button>)}</div>
  <div className="vg-preview"><Preview file={selected} key={selected}/></div>
  {selected===example.demo&&<small>仅供参考，效果样片不会添加到对话。</small>}
  {example.files.includes('earth.jpg')&&<small>地球原图来自 <a href="https://science.nasa.gov/photojournal/earth-pacific-ocean/" target="_blank" rel="noreferrer">NASA/JPL · PIA00123</a></small>}
 </section>;
}

function Gallery({initial,close,onUseReference,disabled}){
 const dialog=useRef(null),pending=useRef(null);
 const [example,setExample]=useState(initial),[busy,setBusy]=useState(false),[error,setError]=useState('');
 useEffect(()=>{
  const el=dialog.current;
  el.showModal();
  return ()=>{pending.current?.abort();el.close()};
 },[]);
 function choose(row){
  if(row===example)return;
  pending.current?.abort();
  setBusy(false);setError('');setExample(row);
 }
 function dismiss(){
  pending.current?.abort();
  close();
 }
 async function apply(){
  if(disabled||busy)return;
  const controller=new AbortController();
  pending.current=controller;
  setBusy(true);setError('');
  try{
   await onUseReference(example,controller.signal);
   if(!controller.signal.aborted)close();
  }catch(err){
   if(!controller.signal.aborted){
    setBusy(false);
    setError(err?.publicMessage||'未能填入示例，请稍后重试。');
   }
  }
 }
 return createPortal(<dialog ref={dialog} className="vg-gallery" aria-label="梵高专区" onCancel={dismiss}>
  <div className="vg-top">
   <b>梵高专区</b>
   <select aria-label="创作方向" value={example.group} onChange={e=>choose(examples.find(x=>x.group===e.target.value))}>
    {directions.map(group=><option key={group}>{group}</option>)}
   </select>
   <button type="button" aria-label="关闭梵高专区" onClick={dismiss}><X size={19}/></button>
  </div>
  <div className="vg-body">
   <div className="vg-list">
    {examples.filter(x=>x.group===example.group).map(row=>
     <button type="button" key={row.id} aria-pressed={row===example} onClick={()=>choose(row)}>{row.title}</button>)}
   </div>
   <section className="vg-detail" key={example.id}>
    <h2>{example.title}</h2>
    <div className="vg-meta"><Paperclip size={14}/>{example.type} · 输出 {example.output}</div>
    <p>{example.prompt}</p>
    <Materials example={example}/>
   </section>
  </div>
  <div className="vg-bottom">
   {error?<span role="alert">{error}</span>:<small>填入后可编辑，不会自动发送</small>}
   <button type="button" className="vg-apply" onClick={apply} disabled={disabled||busy}>
    {busy?'正在准备…':example.files.length?'填入对话和素材':'填入对话'}
   </button>
  </div>
 </dialog>,document.body);
}

export default function VanGoghExamples({disabled,onUseReference}){
 const [selected,open]=useState(null);
 return <section className="van-gogh-examples" aria-label="梵高专区">
  <div className="hint-title">
   <b><Clapperboard size={16}/>梵高专区</b>
   <button type="button" onClick={()=>open(examples[0])}>全部 {examples.length} 个示例 <ArrowUpRight size={15}/></button>
  </div>
  <div className="vg-cards">{featured.map(([id,posters])=>{
   const row=examples.find(item=>item.id===id);
   return <button type="button" key={id} onClick={()=>open(row)}>
    <span className="vg-cover">{posters.map(file=><img key={file} src={examplePosterUrl(file)} alt=""/>)}</span>
    <span>{row.title}</span><ArrowUpRight size={15}/>
   </button>;
  })}</div>
  {selected&&<Gallery initial={selected} close={()=>open(null)} disabled={disabled} onUseReference={onUseReference}/>}
 </section>;
}
