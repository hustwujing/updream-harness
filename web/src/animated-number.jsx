import React,{useEffect,useRef,useState} from 'react';


function countValue(value){
 const number=Number(value);
 return Number.isFinite(number)?Math.max(0,number):0;
}

export function useAnimatedNumber(identity,target,duration=350,initialValue=null,cumulative=false){
 const value=countValue(target);
 const initial=initialValue==null?value:Math.min(value,countValue(initialValue));
 const [display,setDisplay]=useState(initial);
 const animation=useRef({identity,current:initial,target:initial,frame:null});
 useEffect(()=>()=>{
  const state=animation.current;
  if(state.frame!=null)cancelAnimationFrame(state.frame);
  state.frame=null;
 },[]);
 useEffect(()=>{
  const state=animation.current;
  const changed=state.identity!==identity;
  const reduced=globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const next=cumulative&&!changed?Math.max(state.target,value):value;
  if(changed||reduced||duration<=0){
   if(state.frame!=null)cancelAnimationFrame(state.frame);
   Object.assign(state,{identity,current:next,target:next,frame:null});
   setDisplay(next);
   return;
  }
  if(state.frame!=null&&state.target===next)return;
  state.target=next;
  // Keep one frame loop alive across rapid SSE updates. Start and advance it
  // on the same animation clock, even if the tab was suspended at mount.
  if(state.frame!=null||state.current===next)return;
  let start=state.current,goal=next,began=null;
  function step(now){
   if(began==null)began=now;
   const progress=Math.max(0,Math.min(1,(now-began)/duration));
   const eased=1-(1-progress)**3;
   const interpolated=progress===1?goal:start+(goal-start)*eased;
   state.current=cumulative?Math.max(state.current,interpolated):interpolated;
   setDisplay(state.current);
   if(goal!==state.target){
    start=state.current;goal=state.target;began=now;
   }else if(progress===1){
    state.frame=null;
    return;
   }
   state.frame=requestAnimationFrame(step);
  }
  state.frame=requestAnimationFrame(step);
 },[duration,identity,value,cumulative]);
 return animation.current.identity===identity?display:value;
}


export function unicodeCharacterCount(text){return [...String(text||'')].length}

export function UnicodeCharacterCount({identity,text,count:providedCount,className='',label='正在生成'}){
 const count=providedCount==null?unicodeCharacterCount(text):countValue(providedCount);
 const display=useAnimatedNumber(identity,count,500,null,true);
 return <small className={className} data-character-count={Math.round(display)}>
  {label} · <strong>{Math.round(display).toLocaleString()}</strong> 字符
 </small>
}

export function ModelCharacterCount({identity,responseCount,outputCount,className='',label='正在生成',animateFromZero=false,metrics=false}){
 const output=countValue(outputCount),response=Math.max(output,countValue(responseCount));
 const received=useAnimatedNumber(`${identity}:received`,response,500,animateFromZero?0:null,true);
 const outputDisplay=useAnimatedNumber(`${identity}:output`,output,500,animateFromZero?0:null,true);
 const receivedDisplay=Math.max(received,outputDisplay);
 return <small className={className} data-response-character-count={Math.round(receivedDisplay)}
  data-character-count={Math.round(outputDisplay)}>{metrics?<><span>已接收<strong>{Math.round(receivedDisplay).toLocaleString()}<em className="character-unit">字符</em></strong></span><span>正文<strong>{Math.round(outputDisplay).toLocaleString()}<em className="character-unit">字符</em></strong></span></>:<>{label} · 已接收 <strong>{Math.round(receivedDisplay).toLocaleString()}</strong> 字符 · 正文 <strong>{Math.round(outputDisplay).toLocaleString()}</strong> 字符</>}</small>
}

// Roll each place only on carry. The next glyph is clipped until its digit
// moves, so screen readers and text selection see only the current number.
function RollingDigits({value}){
 const digits=String(Math.floor(value));
 const fraction=value-Math.floor(value);
 return <strong className="output-digits">{[...digits].map((digit,index)=>{
  const place=digits.length-index-1;
  const carry=place===0||digits.slice(index+1)==='9'.repeat(place);
  return <React.Fragment key={place}>
   {index>0&&place%3===2?',':null}
   <i data-next={(Number(digit)+1)%10} style={{transform:`translateY(${carry?-100*fraction:0}%)`}}>{digit}</i>
  </React.Fragment>;
 })}</strong>;
}

export function TurnOutputLabel({identity,count,response,streaming,children}){
 const display=useAnimatedNumber(identity,count,420,null,true);
 const received=useAnimatedNumber(identity,response,420,null,true);
 const total=Math.max(received,display);
 if(!streaming||total<1)return children;
 const mixed=response>count&&display>=1;
 return <span className={mixed?'turn-output mixed':'turn-output'}
  data-character-count={Math.floor(display)} data-response-character-count={Math.floor(total)}>
  {response>count?'已接收 ':'已输出 '}<RollingDigits value={total}/>
  {mixed?<>{' · 正文 '}<RollingDigits value={display}/></>:' 字符'}
 </span>;
}
