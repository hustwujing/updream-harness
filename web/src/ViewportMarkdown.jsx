import React,{useEffect,useRef,useState} from 'react';
import {publicAgentText} from './public-agent-text';

let moduleRequest;
export function preloadMarkdown(){
 if(!moduleRequest){
  moduleRequest=import('./AgentMarkdown').then(module=>module.default).catch(()=>{
   moduleRequest=null;
   return null;
  });
 }
 return moduleRequest;
}

// One frame queue for the whole transcript, including messages in a single Turn.
const pending=new Set();
let frame;
function drain(){
 frame=null;
 const start=performance.now();
 let count=0;
 for(const commit of pending){
  pending.delete(commit);
  commit();
  if(++count>=2||performance.now()-start>=6)break;
 }
 if(pending.size)frame=requestAnimationFrame(drain);
}

export default function ViewportMarkdown(props){
 const node=useRef(null);
 const [Renderer,setRenderer]=useState(null);
 useEffect(()=>{
  if(Renderer)node.current.dispatchEvent(new Event('markdown-ready',{bubbles:true}));
 },[Renderer]);
 const [retry,setRetry]=useState(0);
 const [failed,setFailed]=useState(false);
 useEffect(()=>{
  const element=node.current;
  let near=false,disposed=false;
  function commit(){
   if(!near||disposed)return;
   // Do not replace the text node while Find or Copy owns its selection.
   const selection=window.getSelection();
   if(selection&&!selection.isCollapsed&&selection.containsNode(element,true)){
    document.addEventListener('selectionchange',resume);
    return;
   }
   element.style.minHeight='';
   setRenderer(()=>loaded);
  }
  function resume(){
   document.removeEventListener('selectionchange',resume);
   if(near&&!disposed){
    pending.add(commit);
    if(frame==null)frame=requestAnimationFrame(drain);
   }
  }
  let loaded;
  function enter(){
   near=true;
   preloadMarkdown().then(component=>{
    if(disposed||!near)return;
    if(!component){setFailed(true);return}
    loaded=component;
    pending.add(commit);
    if(frame==null)frame=requestAnimationFrame(drain);
   });
  }
  function leave(){
   near=false;
   pending.delete(commit);
   if(element.contains(document.activeElement)||window.getSelection()?.containsNode(element,true))return;
   // Preserve the measured extent when unmounting the expensive subtree.
   const height=element.offsetHeight;
   if(height)element.style.minHeight=height+'px';
   setRenderer(null);
  }
  let observer;
  if(typeof IntersectionObserver==='undefined')enter();
  else{
   observer=new IntersectionObserver(entries=>{
    const visible=entries.at(-1).isIntersecting;
    if(visible&&!near)enter();
    else if(!visible&&near)leave();
   },{root:element.closest('.transcript'),rootMargin:'480px 0px'});
   observer.observe(element);
  }
  return()=>{
   disposed=true;
   document.removeEventListener('selectionchange',resume);
   pending.delete(commit);
   observer?.disconnect();
  };
 },[retry]);
 return <div ref={node} className="agent-copy markdown-copy">
  {Renderer?<Renderer {...props}/>:<span className="message-text-preview">{publicAgentText(props.text)}</span>}
  {failed&&<button onClick={()=>{setFailed(false);setRetry(n=>n+1)}}>格式加载失败，点击重试</button>}
 </div>;
}
