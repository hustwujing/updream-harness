import React,{useLayoutEffect,useMemo,useRef,useState} from 'react';
import {stageNames} from './HarnessRunDetails';
import {formatDuration} from './activity-time';
import {LocateFixed,Maximize,Minus,Plus} from 'lucide-react';

function matching(nodes,category,q,f){
 const term=q.trim().toLowerCase();
 return nodes.filter(n=>(!f||category(n)===f)&&
  [n.role,n.title,n.location_label].join(' ').toLowerCase().includes(term));
}

function StageStrip({node}){
 const rows=Object.entries(stageNames).filter(([key])=>node?.stage_ms?.[key]>0);
 if(!rows.length)return null;
 return <div className="graph-stages" tabIndex={0} role="region" aria-label="已记录阶段耗时">
  {rows.map(([key,label])=><span key={key}>{label} <b>{formatDuration(node.stage_ms[key])}</b></span>)}
  {node.stage_times_partial&&<span>部分记录</span>}
 </div>
}

export function GraphNavigator({viewport,nodes,allNodes,selectedId,select,reveal,category,scale,setScale,
 primary,jump,setJump,width,height,viewWidth,viewHeight,children,gestures}){
 const [query,setQuery]=useState(''),[filter,setFilter]=useState('');
 const [target,setTarget]=useState('');
 const frame=useRef(null);
 const matches=useMemo(()=>matching(allNodes,category,query,filter),[allNodes,query,filter,category]);
 const left=Math.max(0,(viewWidth-width*scale)/2),top=Math.max(0,(viewHeight-height*scale)/2);
 const at=matches.findIndex(n=>n.id===selectedId);
 function focus(id){
  if(!id)return;
  if(!nodes.some(n=>n.id===id))reveal();
  select(id);setTarget(id);setScale(Math.max(1,scale));
 }
 function change(q,f){
  setQuery(q);setFilter(f);
  if(q||f)focus(matching(allNodes,category,q,f)[0]?.id);
 }
 useLayoutEffect(()=>{if(jump){setJump('');focus(jump)}},[jump]);
 // Center the most relevant visible branch once, never interrupt manual navigation on refresh.
 const initial=useRef(true);
 useLayoutEffect(()=>{
  if(!initial.current||!viewWidth||!viewHeight)return;
  initial.current=false;
  if(viewWidth>480||nodes.length<=2)return;
  const node=nodes.find(n=>category(n)==='受阻')||nodes.find(n=>category(n)==='执行中')||nodes[0];
  if(node)setTarget(node.id);
 },[viewWidth,viewHeight,nodes,category]);
 const anchor=useRef(null);
 function zoom(f,x=viewWidth/2,y=viewHeight/2){
  const el=viewport.current,next=Math.min(2,Math.max(.04,scale*f));
  if(scale===next)return;
  anchor.current={x,y,u:(el.scrollLeft+x-left)/scale,v:(el.scrollTop+y-top)/scale};
  setScale(next);
 }
 useLayoutEffect(()=>{
  const el=viewport.current;
  if(target){
   const node=nodes.find(n=>n.id===target);
   if(node)el.scrollTo(left+(node.x+node.width/2)*scale-viewWidth/2,top+(node.y+node.height/2)*scale-viewHeight/2);
   setTarget('');anchor.current=null;
  }else if(anchor.current){
   const {x,y,u,v}=anchor.current;
   el.scrollTo(left+u*scale-x,top+v*scale-y);anchor.current=null;
  }
  updateMap();
 },[target,scale,viewWidth,viewHeight,width,height]);
 useLayoutEffect(()=>{
  const el=viewport.current;
  function wheel(e){
   if(e.ctrlKey||e.metaKey)return;
   e.preventDefault();
   const rect=el.getBoundingClientRect();
   zoom(Math.exp(-Math.max(-200,Math.min(200,e.deltaY))*.0016),e.clientX-rect.left,e.clientY-rect.top);
  }
  el.addEventListener('wheel',wheel,{passive:false});
  return ()=>el.removeEventListener('wheel',wheel);
 });
 function updateMap(){
  const el=viewport.current,box=frame.current;
  if(!box||!el)return;
  const x=Math.max(0,(el.scrollLeft-left)/scale),y=Math.max(0,(el.scrollTop-top)/scale);
  for(const [key,value] of Object.entries({x,y,width:Math.min(width-x,viewWidth/scale),height:Math.min(height-y,viewHeight/scale)}))
   box.setAttribute(key,value);
 }
 const minimap=width*scale>viewWidth+2||height*scale>viewHeight+2;
 return <div className="graph-stage">
  <div className="graph-find">
   <select aria-label="筛选节点状态" value={filter} onChange={e=>change(query,e.target.value)}>
    <option value="">全部状态</option>
    {['执行中','受阻','等待中','已完成','其他'].map(v=><option key={v}>{v}</option>)}
   </select>
   <input type="search" placeholder="定位节点" aria-label="定位节点" value={query}
    onChange={e=>change(e.target.value,filter)} onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing)focus(matches[(at+1)%matches.length]?.id)}}/>
   <button disabled={!matches.length} onClick={()=>focus(matches[(at+1)%matches.length]?.id)}>
    {query||filter?(matches.length?(at+1)+'/'+matches.length:'无匹配'):'下一个'}</button>
   <button className="graph-warn" onClick={()=>change('','受阻')}>定位受阻</button>
  </div>
  <div className="execution-graph-viewport" ref={viewport} {...gestures} onScroll={updateMap}>
   <div style={{width:width*scale,height:height*scale,marginLeft:left,marginTop:top,overflow:'hidden'}}>
    <div className="execution-graph-canvas" style={{width,height,transform:'scale('+scale+')',transformOrigin:'0 0'}}>{children}</div>
   </div>
  </div>
  {minimap&&<svg className="graph-map" aria-label="运行图缩略导航" viewBox={'0 0 '+width+' '+height} onClick={e=>{
   const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(e.currentTarget.getScreenCTM().inverse());
   viewport.current.scrollTo(left+p.x*scale-viewWidth/2,top+p.y*scale-viewHeight/2);
  }}>
   {nodes.map(n=><rect key={n.id} x={n.x} y={n.y} width={n.width} height={n.height} data-status={category(n)}/>)}
   <rect ref={frame} fill="none" stroke="white" strokeWidth="1.5" vectorEffect="non-scaling-stroke"/>
  </svg>}
  <div className="graph-zoom">
   <StageStrip node={primary}/>
   <button title="缩小" onClick={()=>zoom(.8)}><Minus size={16}/></button>
   <button title="原始大小" onClick={()=>zoom(1/scale)}>{Math.round(scale*100)}%</button>
   <button title="放大" onClick={()=>zoom(1.25)}><Plus size={16}/></button>
   <button title="适应画布" onClick={()=>setScale(Math.min(1.35,viewWidth/width,viewHeight/height))}><Maximize size={15}/>适应画布</button>
   <button title="定位选中节点" disabled={!selectedId} onClick={()=>focus(selectedId)}><LocateFixed size={16}/></button>
  </div>
 </div>
}
