import React,{useEffect} from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {ArrowLeft,Download} from 'lucide-react';
import guide from './task-api.md?raw';
import example from './vela_tasks.py?raw';
import './task-guide.css';

const sections=guide.trim().split(/^## /m).slice(1).map(section=>{
 const [title,...lines]=section.split('\n');
 const [id,...label]=title.split(' ');
 return {id,title:label.join(' '),body:lines.join('\n')};
});

export default function TaskGuide(){
 useEffect(()=>{
  document.title='第三方接入文档 · Vela 任务中心';
  document.getElementById(location.hash.slice(1))?.scrollIntoView();
 },[]);
 return <div className="task-guide">
  <header><a href="./"><ArrowLeft size={16}/>任务中心</a>
   <a download="vela_tasks.py" href={'data:text/plain;charset=utf-8,'+encodeURIComponent(example)}>
    <Download size={16}/>下载 Python 示例</a></header>
  <div className="guide-layout">
   <nav aria-label="接入文档目录">{sections.map(({id,title})=>
    <a key={id} href={'#'+id}>{title}</a>)}</nav>
   <main>
    <small>VELA　/　TASK API　·　V1</small>
    <h1>第三方接入文档</h1>
    <p>由你的业务服务签名提交任务，按任务 ID 查询进度、处理确认并取回交付物。</p>
    {sections.map(({id,title,body})=><section id={id} key={id}>
     <h2><a href={'#'+id}>{title}</a></h2>
     <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml>{body}</ReactMarkdown>
     {id==='python'&&<details><summary>查看完整 Python 源码</summary><pre><code>{example}</code></pre></details>}
    </section>)}
   </main>
  </div>
 </div>;
}
