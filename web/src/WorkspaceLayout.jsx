import React,{useEffect,useLayoutEffect,useRef,useState} from 'react';
import {Activity,FolderOpen,PanelRightClose,Terminal} from 'lucide-react';


const minConversation=466;

function savedSize(key,min,preferred){
 try{
  const width=Number(localStorage.getItem(key));
  if(Number.isFinite(width)&&width>=min)return width;
 }catch{}
 return preferred;
}

function useNarrowScreen(){
 const [small,setSmall]=useState(()=>matchMedia('(max-width:820px)').matches);
 useEffect(()=>{
  const media=matchMedia('(max-width:820px)');
  const update=()=>setSmall(media.matches);
  media.addEventListener('change',update);
  return ()=>media.removeEventListener('change',update);
 },[]);
 return small;
}

const dockPreference='vela.workspace.desktop.open';

export function useWorkspace(thread){
 const mobile=useNarrowScreen();
 const [choice,choose]=useState(null);
 const [focus,setFocus]=useState(false);
 const [collapsed,setCollapsed]=useState(false);
 const id=thread?.id||'';
 const [desktopOpen,setDesktopOpen]=useState(()=>{
  try{return localStorage.getItem(dockPreference)!=='false'}catch{return true}
 });
 const selected=choice?.thread===id&&choice.mobile===mobile?choice:null;
 const view=selected?.view||'progress';
 const open=!focus&&(mobile?Boolean(selected?.open):desktopOpen);
 function setPanel(open,view){
  choose({thread:id,mobile,view,open});
  if(!mobile){
   setDesktopOpen(open);
   try{localStorage.setItem(dockPreference,String(open))}catch{}
  }
 }
 function switchTo(view){
  setFocus(false);
  setPanel(true,view);
 }
 function close(){setPanel(false,view)}
 useEffect(()=>{choose(null);setFocus(false)},[id,mobile]);
 useEffect(()=>{
  if(!open&&!focus)return;
  function escape(e){
   if(e.key!=='Escape'||document.querySelector('[aria-modal="true"],dialog[open],.media-preview,.auth-overlay'))return;
   if(focus)setFocus(false);
   else if(mobile)close();
  }
  window.addEventListener('keydown',escape);
  return()=>window.removeEventListener('keydown',escape);
 },[open,mobile,focus,view,id]);
 return {open,view,close,mobile,focus,collapsed:collapsed||focus,switchTo,
  toggleNavigation:()=>{setFocus(false);setCollapsed(!collapsed)},
  toggleFocus:()=>setFocus(!focus)};
}

// Keep the last active content mounted until its exit finishes. Changes to
// elapsed time, labels and workspace tabs must not restart the transition.
export function StatusChip({running,skipEntry=false,mobile,expanded,onToggle,children}){
 const button=useRef(null),motion=useRef(null),last=useRef(null);
 const [mounted,setMounted]=useState(running);
 const openingActive=useRef(skipEntry&&running);
 // A filled animation retains the detached button when switching active threads.
 useLayoutEffect(()=>()=>{motion.current?.cancel();motion.current=null},[]);
 useLayoutEffect(()=>{if(running)last.current=children},[running,children]);
 useLayoutEffect(()=>{
  const el=button.current;
  // An already running turn does not start again on a rapid thread switch.
  if(openingActive.current){openingActive.current=false;return}
  if(!el)return;
  if(running)setMounted(true);
  if(!el.animate||matchMedia('(prefers-reduced-motion: reduce)').matches){
   motion.current?.cancel();
   setMounted(running);
   return;
  }
  let animation=motion.current;
  if(animation?.playState==='running'){
   animation.reverse();
  }else{
   // A new run can start while the previous exit is still holding its last frame.
   animation?.cancel();
   // Give the occupied space back on the same curve as the visual scale.
   const style=getComputedStyle(el);
   const gap=parseFloat(getComputedStyle(el.parentElement).gap)||0;
   const side=mobile?'marginTop':'marginLeft';
   const extent=mobile?el.offsetHeight+parseFloat(style.marginBottom):el.offsetWidth+parseFloat(style.marginRight);
   animation=el.animate([
    {opacity:0,transform:'scale(.12,.55)',[side]:-(extent+gap)+'px'},
    {opacity:1,transform:'scale(1)',[side]:'0px'}
   ],{duration:300,easing:'cubic-bezier(.4,0,.2,1)',direction:running?'normal':'reverse',fill:'both'});
   motion.current=animation;
  }
  animation.onfinish=()=>{
   if(!running){
    // Keep the filled exit frame until React detaches the button. Cancelling
    // here would restore its full size and opacity for a frame.
    setMounted(false);
    return;
   }
   animation.cancel();
   motion.current=null;
  };
  return()=>{animation.onfinish=null};
 },[running,mobile]);
 useLayoutEffect(()=>{
  if(!mounted&&!running){
   motion.current?.cancel();
   motion.current=null;
   last.current=null;
  }
 },[mounted,running]);
 if(!running&&!mounted)return null;
 return <button type="button" className="status-chip" ref={button} inert={!running}
   aria-label="查看执行进度" aria-expanded={expanded} onClick={onToggle}>
  {running?children:last.current}
 </button>;
}

export function WorkspaceTabs({view,onChange,onClose}){
 return <header>
  <div className="inspector-switch">
   {[[Activity,'progress','进度'],[FolderOpen,'workspace','文件'],[Terminal,'sandbox','沙箱']].map(([Icon,key,label])=>
    <button type="button" key={key} className={view===key?'active':''} aria-pressed={view===key}
     onClick={()=>onChange(key)}><Icon size={15}/>{label}</button>)}
  </div>
  <button className="icon-button" title="收起工作区" onClick={onClose}><PanelRightClose size={17}/></button>
 </header>
}

// Use a single CSS track size for the panel and the handle. Pointer moves
// never update conversation state, so the transcript stays mounted.
export function WorkspaceDivider({mobile}){
 const key=mobile?'vela.workspace.height':'vela.workspace.width';
 const min=mobile?180:304;
 const initial=()=>mobile?Math.round(innerHeight*.72):328;
 const position=e=>mobile?e.clientY:e.clientX;
 const ref=useRef(null);
 const preferred=useRef(null);
 const drag=useRef(null);
 const bounds=useRef({});
 function update(value,save=false){
  const divider=ref.current;
  const width=Math.round(Math.max(min,Math.min(bounds.current.max,value)));
  divider.parentElement.style.setProperty(mobile?'--sheet-height':'--dock-width',width+'px');
  divider.setAttribute('aria-valuenow',width);
  divider.setAttribute('aria-valuetext',`工作区 ${width} 像素`);
  if(save){
   preferred.current=width;
   try{localStorage.setItem(key,String(width))}catch{}
  }
 }
 useLayoutEffect(()=>{
  const el=ref.current,root=el.parentElement,nav=root.querySelector('.sidebar');
  preferred.current=savedSize(key,min,initial());
  function resize(){
   const box=root.getBoundingClientRect();
   const navWidth=getComputedStyle(nav).position==='fixed'?0:nav.offsetWidth;
   const max=Math.max(min,Math.floor(mobile?box.height*.9:box.width-navWidth-minConversation));
   bounds.current={max};
   el.setAttribute('aria-valuemax',max);
   update(preferred.current);
  }
  const observer=new ResizeObserver(resize);
  observer.observe(root);
  observer.observe(nav);
  resize();
  return()=>{observer.disconnect();root.classList.remove('resizing')};
 },[]);
 function finish(e){
  if(drag.current?.id!==e.pointerId)return;
  const value=drag.current;
  drag.current=null;
  ref.current.parentElement.classList.remove('resizing');
  if(e.type==='pointerup')update(value.width+value.x-position(e),true);
  else update(preferred.current);
 }
 return <div ref={ref} role="separator" aria-label={mobile?'调整工作区高度':'调整工作区宽度'} aria-controls="workspace"
  aria-orientation={mobile?'horizontal':'vertical'} aria-valuemin={min} tabIndex={0} className={'workspace-divider'+(mobile?' sheet-grip':'')}
  title="拖动调整工作区大小，双击恢复默认。方向键微调，Home 恢复默认"
  onPointerDown={e=>{
   if(!e.isPrimary||e.button!==0)return;
   const el=e.currentTarget;
   drag.current={id:e.pointerId,x:position(e),width:Number(el.getAttribute('aria-valuenow'))};
   el.setPointerCapture(e.pointerId);
   el.parentElement.classList.add('resizing');
  }}
  onPointerMove={e=>{const d=drag.current;if(d?.id===e.pointerId)update(d.width+d.x-position(e))}}
  onPointerUp={finish} onLostPointerCapture={finish} onPointerCancel={finish}
  onDoubleClick={()=>update(initial(),true)}
  onKeyDown={e=>{
   const step=e.shiftKey?48:12;
   const width=Number(e.currentTarget.getAttribute('aria-valuenow'));
   const arrows=mobile?{ArrowUp:width+step,ArrowDown:width-step}:{ArrowLeft:width+step,ArrowRight:width-step};
   const target={...arrows,Home:initial(),End:bounds.current.max}[e.key];
   if(target!==undefined){e.preventDefault();update(target,true)}
  }}/>;
}
