import React,{useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {ArrowUpRight,ChevronDown,Shuffle,X,Paperclip,Package,Pause,Play,PanelsTopLeft,Plus,Search,ChartNoAxesColumn,FileText,CodeXml,Image,Video,Presentation,Globe,BookOpen,AudioLines,Workflow,FolderOpen,Blocks} from 'lucide-react';
import brand from './assets/brand/vela-mark.svg?no-inline';
import groups from './examples.json';

const icons={ChartNoAxesColumn,FileText,CodeXml,Image,Video,Presentation,Globe,BookOpen,AudioLines,Workflow,FolderOpen,Blocks};
const showcase=[
 [[0,0,'找出销售额下滑的原因，拆解销量与价格的影响'],[4,2,'把旅行素材剪成 30 秒竖屏短片，保留沿途原声'],[5,1,'把产品简介做成十分钟路演稿，附逐页讲解提示']],
 [[6,1,'搭一个按日期、渠道筛选的交互式订单看板'],[1,0,'把周会录音整理成决策、责任人和截止时间'],[8,5,'从访谈中剪出讨论交付时间的片段，附时间索引']],
 [[2,0,'按拍摄年月整理照片，先预览再归档'],[3,0,'设计一张荧光绿跑道穿过城市的夜跑海报'],[7,0,'从权限、定价与迁移成本比较三款知识库工具']],
 [[9,0,'用泳道图讲清退款流程，标注异常处理分支'],[10,3,'提取发票明细，标出疑似重复的凭证'],[11,0,'把团队周报模板变成可复用的个人 Skill']]
]

function draw(el,task,t){
 const w=el.clientWidth,h=el.clientHeight
 if(!w||!h)return
 const d=Math.min(2,devicePixelRatio)
 if(el.width!==Math.round(w*d)||el.height!==Math.round(h*d)){el.width=Math.round(w*d);el.height=Math.round(h*d)}
 const c=el.getContext('2d');c.setTransform(d,0,0,d,0,0);c.clearRect(0,0,w,h)
 const grad=c.createLinearGradient(0,0,w,0)
 if(task){grad.addColorStop(0,'#4eafa9');grad.addColorStop(.46,'#72f6d0');grad.addColorStop(1,'#6db9e6')}
 else{grad.addColorStop(0,'#20a69c');grad.addColorStop(.28,'#66bfac');grad.addColorStop(.43,'#f5ffff');grad.addColorStop(.58,'#fff');grad.addColorStop(.75,'#74c4d7');grad.addColorStop(1,'#508fc7')}
 const y=(x,r)=>task?.618+(.05+.085*r)*Math.sin(6.9*x-1.9*r+t*.35)+.033*Math.sin(11*x+t*.65+r):.51+.16*Math.sin(6.3*x-1.6+t*.16+r*.7)+.055*Math.sin(10*x+t*.42+r*.4)+.37*(r-.5)
 c.lineWidth=task?.85:.8;c.strokeStyle=grad
 for(let i=0;i<=40;i++){
  const r=i/40;c.beginPath();c.globalAlpha=task?.24:.17
  for(let j=0;j<=140;j++)c.lineTo(w*j/140,h*y(j/140,r))
  c.stroke()
 }
 for(let j=0;j<10;j++){
  const x=(j*.318+t*(.011+.001*(j%3)))%1,r=(j*7%10)/10
  const a=task?1:Math.min(1,Math.max(0,Math.abs(x-.5)*8-1.55))
  const py=y(x,r)*h
  for(const [radius,alpha] of [[13,.055],[7,.14],[2.6,.95]]){
   c.fillStyle=task?'#99ffe0':x<.5?'#2eaf98':'#368fbd';c.globalAlpha=alpha*a
   c.beginPath();c.arc(x*w,py,radius*(1+.13*Math.sin(t*1.7+j)),0,2*Math.PI);c.fill()
  }
 }
}

function drawRun(el,t){
 const w=el.clientWidth,h=el.clientHeight,d=Math.min(2,devicePixelRatio)
 if(el.width!==Math.round(w*d)||el.height!==Math.round(h*d)){el.width=w*d;el.height=h*d}
 const c=el.getContext('2d');c.setTransform(w*d/800,0,0,h*d/200,0,0);c.clearRect(0,0,800,200)
 const grad=c.createLinearGradient(305,0,800,0)
 for(const [p,v] of [[0,'#80fadb00'],[.35,'#32c9bc'],[.61,'#a4ffe0'],[.82,'#58c4ef'],[1,'#6998d9']])grad.addColorStop(p,v)
 c.strokeStyle=grad
 function y(x,r){return 108+Math.sin(x*.015+t*.6+r*2)*32+Math.sin(x*.027-t*.25+r*2.8)*12+50*(r-.5)}
 for(let i=0;i<53;i++){c.globalAlpha=.14+.22*Math.pow(Math.sin(i*.1+t*.4),4);c.lineWidth=.74;c.beginPath();for(let x=306;x<805;x+=3)c.lineTo(x,y(x,i/52));c.stroke()}
 for(let i=0;i<140;i++){
  const x=370+((i*51+t*14)%440),py=y(x,(i*13%37)/37)+Math.sin(i*338)*(i%5===0?0:32)
  c.fillStyle='#a4ffe7';c.globalAlpha=(x-370)/450*(.58+.4*Math.sin(i+t))
  const r=i%17===0?2.6:1;c.beginPath();c.arc(x,py,r,0,7);c.fill()
  if(r>2){c.globalAlpha*=.18;c.beginPath();c.arc(x,py,9,0,7);c.fill()}
 }
}

export function Motion({task=false,run=false}){
 const ref=useRef(null);
 const [paused,setPaused]=useState(()=>matchMedia('(prefers-reduced-motion: reduce)').matches);
 useEffect(()=>{
  const el=ref.current;
  const render=time=>run?drawRun(el,time):draw(el,task,time);
  let frame,last=0,visible=false;
  function animate(now){
   if(now-last>=45){render(now/1000);last=now}
   frame=requestAnimationFrame(animate);
  }
  function sync(){
   cancelAnimationFrame(frame);
   if(visible&&!document.hidden&&!paused)frame=requestAnimationFrame(animate);
  }
  const view=new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;sync()});
  const size=new ResizeObserver(()=>render(last/1000));
  view.observe(el);size.observe(el);
  document.addEventListener('visibilitychange',sync);
  return ()=>{view.disconnect();size.disconnect();cancelAnimationFrame(frame);document.removeEventListener('visibilitychange',sync)};
 },[task,run,paused]);
 return <div className={'vela-scene'+(paused?' still':'')}>
  <canvas ref={ref} aria-hidden="true"/>
  {!task&&!run&&<><div className="vela-orbit"><img src={brand} alt="Vela"/></div>
   <h2>今天想做什么？</h2><p>从一个想法开始，和 Vela 一起把它做出来。</p></>}
  <button type="button" aria-label={paused?'播放背景动效':'暂停背景动效'} onClick={()=>setPaused(!paused)}>
   {paused?<Play size={16}/>:<Pause size={16}/>}
  </button>
 </div>
}

function Book({initial,task,close,apply,disabled}){
 const ref=useRef(null);
 const [[category,index],select]=useState(initial);
 const group=groups[category],example=group.examples[index];
 useEffect(()=>{const dialog=ref.current;dialog.showModal();return ()=>dialog.close()},[]);
 return createPortal(<dialog className="vela-book" ref={ref} aria-label="示例库" onCancel={close}>
  <div className="booktop"><b>示例库</b>
   <select id="category" aria-label="示例分类" value={category} onChange={e=>select([Number(e.target.value),0])}>
    {groups.map((g,i)=><option key={g.name} value={i}>{g.name}</option>)}
   </select><button aria-label="关闭示例" onClick={close}><X/></button>
  </div>
  <div className="bookbody">
   <div id="pick">{group.examples.map(({title},i)=><button key={title} aria-pressed={i===index} onClick={()=>select([category,i])}><small>0{i+1}</small>{title}</button>)}</div>
   <div className="bookdetail">
    <b id="subject">{example.title}</b>
    <div className="book-meta"><span><Paperclip/>需要 {example.material}</span><span><Package/>输出 {example.output}</span></div>
    <div id="prompt">{example.prompt}</div>
    <div className="bookbar"><small>填入后可编辑，不会自动发送</small>
     <button id="apply" disabled={disabled} onClick={()=>{close();apply(example)}}>{task?'填入任务':'填入对话'}<ArrowUpRight size={17}/></button>
    </div>
   </div>
  </div>
 </dialog>,document.body)
}

export function Examples({task=false,disabled,apply}){
 const [page,setPage]=useState(0),[expanded,expand]=useState(false),[book,open]=useState(null);
 const chips=groups.map(({name,icon},i)=>{
  const Icon=icons[icon];
  return <button type="button" key={name} onClick={()=>open([i,0])}><Icon size={17}/>{name}</button>
 });
 return <div className="vela-examples">
  {!task&&<><div id="chips">{chips.slice(0,6)}
   <button type="button" id="expand" aria-expanded={expanded} aria-label={expanded?'收起':'更多方向'} onClick={()=>expand(!expanded)}><ChevronDown size={16}/></button>
  </div>{expanded&&<div id="more">{chips.slice(6)}</div>}</>}
  <div id="inspiration">
   <div className="hint-title">试试这些示例
    {task?<button type="button" onClick={()=>open([0,0])}>全部示例 <ArrowUpRight size={15}/></button>:
     <button type="button" onClick={()=>setPage((page+1)%showcase.length)}><Shuffle size={15}/>换一组</button>}
   </div>
   <div id="samples">{showcase[page].map(([i,j,label])=>
    <button type="button" key={i} onClick={()=>open([i,j])}><small>{groups[i].examples[j].title}<ArrowUpRight size={15}/></small>{label}</button>)}</div>
  </div>
  {book&&<Book initial={book} task={task} disabled={disabled} close={()=>open(null)} apply={apply}/>}
 </div>
}

export function ModeLink({task=false}){
 return task?<a className="mode-link secondary" href={globalThis.__ALI_CHAT_URL__||'../'}><Plus size={17}/>新对话</a>:
  <a className="mode-link secondary" href="task-client/"><PanelsTopLeft size={16}/>任务中心</a>
}

export function HistorySearch({query,setQuery}){
 return <label className="thread-search"><Search size={16}/><input type="search" aria-label="搜索对话" placeholder="搜索会话和任务" value={query} onChange={e=>setQuery(e.target.value)}/></label>
}

// Each history request goes to its own application with the browser's existing identity.
export function OtherHistory({task=false,query}){
 const [page,setPage]=useState(null),[reload,retry]=useState(0);
 const base=new URL(document.baseURI);
 const sibling=task?'../':'task-client/';
 const mounted=task?base.pathname.endsWith('/task-client/'):base.pathname!=='/';
 useEffect(()=>{
  if(!mounted)return;
  let controller;
  async function load(){
   if(document.hidden)return;
   controller?.abort();
   controller=new AbortController();
   const {signal}=controller;
   try{
    const response=await fetch(sibling+(task?'api/threads?archived=false':'api/tasks'),{signal,mode:'same-origin',cache:'no-store'});
    if(!response.ok)throw Error();
    const data=await response.json(),rows=task?data:data.items;
    if(!Array.isArray(rows))throw Error();
    if(!signal.aborted)setPage({rows,more:data.has_more});
   }catch{if(!signal.aborted)setPage({error:true})}
  }
  load();document.addEventListener('visibilitychange',load);
  return ()=>{controller?.abort();document.removeEventListener('visibilitychange',load)};
 },[task,mounted,reload,sibling]);
 const title=task?'会话':'任务';
 const rows=page?.rows?.filter(row=>row.title?.toLowerCase().includes(query.trim().toLowerCase()))||[];
 return <details open><summary>{title}列表 {page?.rows&&<small>{rows.length}{page.more?'+':''}</small>}</summary>
  {!mounted?<a href={sibling}>查看{title}</a>:page?.error?<button onClick={()=>retry(reload+1)}>读取失败，重试</button>:
   !page?<p>正在读取…</p>:<>
    {rows.map(row=>{
     const id=task?row.id:row.task_id;
     return <a key={id} href={sibling+'?'+(task?'thread':'task')+'='+encodeURIComponent(id)}><b>{row.title}</b></a>
    })}
    {!rows.length&&<p>{query?'没有匹配的'+title:'暂无'+title}</p>}
    {page.more&&<a href={sibling}>查看全部任务</a>}
   </>}
 </details>
}
