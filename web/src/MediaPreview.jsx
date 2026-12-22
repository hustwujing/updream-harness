import React,{useEffect,useState} from 'react';
import {Download,File,X} from 'lucide-react';
import {mediaSource,previewKind} from './file-preview';

const DocumentPreview=React.lazy(()=>import('./DocumentPreview'));
const Model3DPreview=React.lazy(()=>import('./Model3DPreview'));

export default function MediaPreview({value,onClose}){
 const [text,setText]=useState('');
 useEffect(()=>{
  setText('');
  if(value?.mime?.startsWith('text/')&&previewKind(value)!=='site')fetch(value.url)
   .then(response=>response.ok?response.text():Promise.reject()).then(setText)
   .catch(()=>setText('无法加载文本预览'));
 },[value]);
 if(!value)return null;
 const kind=previewKind(value),document=['pdf','presentation','document','spreadsheet'].includes(kind);
 const wide=document||['model3d','site'].includes(kind);
 return <div className="media-preview" role="dialog" aria-modal="true" onClick={onClose}>
  <div className={wide?'document-preview-shell':''} onClick={event=>event.stopPropagation()}>
   <header><b>{value.name}</b><a href={value.download} download><Download size={15}/>下载</a>
    <button onClick={onClose} aria-label="关闭预览"><X size={18}/></button></header>
   {kind==='image'?<img src={mediaSource(value.url)} alt={value.name}/>:
    kind==='video'?<video src={mediaSource(value.url)} controls autoPlay/>:
    kind==='audio'?<audio src={mediaSource(value.url)} controls autoPlay/>:
    kind==='model3d'?<React.Suspense fallback={<div className="preview-loading">正在加载 3D 查看器…</div>}><Model3DPreview value={value}/></React.Suspense>:
    kind==='site'?<iframe className="site-preview-frame" src={value.url} title={value.name} sandbox="allow-scripts allow-forms allow-modals allow-pointer-lock allow-downloads"/>:
    kind==='text'?<pre>{text||'正在加载…'}</pre>:
    document?<React.Suspense fallback={<div className="preview-loading">正在加载预览组件…</div>}><DocumentPreview value={value} kind={kind}/></React.Suspense>:
    <div className="preview-unsupported"><File size={28}/><p>此格式暂不支持在线预览</p><a href={value.download} download><Download size={14}/>下载文件</a></div>}
  </div>
 </div>;
}
