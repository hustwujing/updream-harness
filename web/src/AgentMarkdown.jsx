import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {Download} from 'lucide-react';
import {apiUrl} from './api';
import {mediaSource,previewable} from './file-preview';

import {publicAgentText,internalPreviewUrl} from './public-agent-text';
export {publicAgentText,internalPreviewUrl} from './public-agent-text';

export function workspaceFile(href,artifacts,files){
 let path;try{path=decodeURIComponent(href||'')}catch{return null}
 if(!path.startsWith('/workspace/'))return null;
 if(path.split('/').some(part=>part==='..'))return null;
 const output=path.replace(/^\/workspace\/(?:project\/)?outputs\//,'');
 if(output!==path){
  const artifact=artifacts.find(item=>item.summary===output&&item.payload?.artifact_id);
  if(artifact)return {id:artifact.payload.artifact_id,source:'artifact',name:output,mime:artifact.payload.mime||'application/octet-stream',download:apiUrl(`artifacts/${artifact.payload.artifact_id}`),previewUrl:apiUrl(`previews/artifact/${artifact.payload.artifact_id}`)};
 }
 const managed=path.replace(/^\/workspace\/project\//,'');
 const file=files.find(item=>item.path===managed || (output!==path&&item.path===`artifacts/${output}`));
 return file?{id:file.id,source:'project-file',name:file.path,mime:file.mime,download:apiUrl(`project-files/${file.id}`),previewUrl:apiUrl(`previews/project-file/${file.id}`)}:null;
}

const Formatted=React.memo(function Formatted({text,artifacts,files,onPreview}){
 const components={
  a:({href,children})=>{
   if(internalPreviewUrl(href))return <span className="message-file-pending">请使用页面中的“打开预览”</span>;
   const file=workspaceFile(href,artifacts,files);
   if(file){
    const preview=previewable(file);
    const open=event=>{if(preview){event.preventDefault();onPreview({...file,url:`${file.download}?inline=true`})}};
    return <span className="message-file"><a href={file.download} onClick={open} download={!preview}>{children}</a>{preview&&<a className="message-download" href={file.download} download title="下载文件" aria-label={`下载 ${file.name}`}><Download size={13}/></a>}</span>;
   }
   if(href?.startsWith('/workspace/'))return <span className="message-file-pending" title="文件保存完成后即可打开">{children} <small>等待文件保存</small></span>;
   if(!href)return <span>{children}</span>;
   return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
  },
  img:({src,alt})=>{
   const file=workspaceFile(src,artifacts,files);
   if(!file)return <span>{alt||'图片尚未保存'}</span>;
   return <button className="message-image" onClick={()=>onPreview({...file,url:`${file.download}?inline=true`})}><img src={mediaSource(`${file.download}?inline=true`)} alt={alt||file.name}/></button>;
  },
 };
 return <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml components={components}>{text}</ReactMarkdown>;
},(a,b)=>a.text===b.text&&a.files===b.files&&a.onPreview===b.onPreview&&
 (a.artifacts===b.artifacts||(a.artifacts?.length===b.artifacts?.length&&
  a.artifacts?.every((item,i)=>item===b.artifacts[i]))));

// Smooth only small foreground bursts. Never queue whole replies or hold back
// a completed snapshot. Segment the appended portion only, including emoji.
let segmenter;
export function burstFrames(gap,length){
 if(length>512||length<4||gap<60)return 1;
 if(gap>=240)return length>=12?3:2;
 return length>=8?2:1;
}

function LiveTail({text,gap}){
 const previous=React.useRef('');
 const [shown,setShown]=React.useState(null);
 const slices=React.useMemo(()=>{
  const base=previous.current;
  const frames=burstFrames(gap,text.length-base.length);
  if(frames===1||!text.startsWith(base)||document.hidden||
     !globalThis.Intl?.Segmenter||window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)return [text];
  segmenter??=new Intl.Segmenter(undefined,{granularity:'grapheme'});
  const parts=Array.from(segmenter.segment(text.slice(base.length)));
  const count=Math.min(frames,parts.length);
  return Array.from({length:count},(_,i)=>i+1===count?text:
   text.slice(0,base.length+parts[Math.floor(parts.length*(i+1)/count)].index));
 },[text,gap]);
 React.useLayoutEffect(()=>{
  previous.current=text;
  if(slices.length===1)return;
  let index=0,frame;
  const finish=()=>{cancelAnimationFrame(frame);setShown({slices,text})};
  const advance=()=>{
   if(++index===slices.length-1){clearTimeout(timer);finish();return}
   setShown({slices,text:slices[index]});
   frame=requestAnimationFrame(advance);
  };
  const timer=setTimeout(finish,48);
  frame=requestAnimationFrame(advance);
  return ()=>{cancelAnimationFrame(frame);clearTimeout(timer)};
 },[text,slices]);
 return <span className="message-text-preview stream-tail">{shown?.slices===slices?shown.text:slices[0]}</span>;
}

export default function AgentMarkdown({text,streaming,...props}){
 // Scrub the entire message before splitting. A delta can complete a private marker or URL.
 const visible=publicAgentText(text);
 const [formatted,setFormatted]=React.useState(visible);
 const append=streaming&&visible.startsWith(formatted)&&visible!==formatted;
 const last=React.useRef(null);
 const previousArrival=React.useRef(null);
 const arrival=React.useMemo(()=>performance.now(),[visible]);
 const gap=React.useMemo(()=>previousArrival.current===null?0:arrival-previousArrival.current,[arrival]);
 React.useLayoutEffect(()=>{previousArrival.current=arrival},[arrival]);
 React.useEffect(()=>{
  if(!append){
   last.current=null;
   if(formatted!==visible)setFormatted(visible);
   return;
  }
  // Give large replies a longer reuse window while the stream is busy.
  const now=performance.now();
  last.current??=now;
  const timer=setTimeout(()=>{
   last.current=null;
   React.startTransition(()=>setFormatted(visible));
  },Math.min(320,Math.max(0,Math.min(6000,1500+visible.length/2)-(now-last.current))));
  return ()=>clearTimeout(timer);
 },[append,visible,formatted]);
 return <><Formatted {...props} text={append?formatted:visible}/>
  {append&&<LiveTail text={visible.slice(formatted.length)} gap={gap}/>}
 </>;
}
