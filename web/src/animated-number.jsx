import React,{useEffect,useRef,useState} from 'react';


export function useAnimatedNumber(identity,target,duration=350,initialValue=null){
 const value=Math.max(0,Number(target||0)),initial=initialValue==null?value:Math.max(0,Number(initialValue||0)),[display,setDisplay]=useState(initial),current=useRef(initial),key=useRef(identity);
 useEffect(()=>{const reduced=globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  if(key.current!==identity||reduced){key.current=identity;current.current=value;setDisplay(value);return}
  const start=current.current,change=value-start;if(!change)return;const began=performance.now();let frame=0;
  const step=now=>{const progress=Math.min(1,(now-began)/duration),eased=1-Math.pow(1-progress,3),next=start+change*eased;current.current=next;setDisplay(next);if(progress<1)frame=requestAnimationFrame(step)};
  frame=requestAnimationFrame(step);return()=>cancelAnimationFrame(frame)
 },[duration,identity,value]);return display
}


export function unicodeCharacterCount(text){return [...String(text||'')].length}

export function UnicodeCharacterCount({identity,text,count:providedCount,className='',label='正在生成'}){
 const count=providedCount==null?unicodeCharacterCount(text):Math.max(0,Number(providedCount||0));
 const display=useAnimatedNumber(identity,count,500);
 return <small className={className} data-character-count={Math.round(display)}>
  {label} · <strong>{Math.round(display).toLocaleString()}</strong> 字符
 </small>
}

export function ModelCharacterCount({identity,responseCount,outputCount,className='',label='正在生成',animateFromZero=false}){
 const output=Math.max(0,Number(outputCount||0)),response=Math.max(output,Number(responseCount||0));
 const receivedDisplay=useAnimatedNumber(`${identity}:received`,response,500,animateFromZero?0:null);
 const outputDisplay=useAnimatedNumber(`${identity}:output`,output,500,animateFromZero?0:null);
 return <small className={className} data-response-character-count={Math.round(receivedDisplay)}
  data-character-count={Math.round(outputDisplay)}>{label} · 已接收 <strong>{Math.round(receivedDisplay).toLocaleString()}</strong> 字符 · 正文 <strong>{Math.round(outputDisplay).toLocaleString()}</strong> 字符</small>
}
