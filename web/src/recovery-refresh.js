import {useEffect,useRef,useState} from 'react';

export const CONNECTION_WARNING_DELAY_MS=30000;

export function usePersistentFailure(failed,delay=CONNECTION_WARNING_DELAY_MS){
 const [visible,setVisible]=useState(false);
 useEffect(()=>{if(!failed){setVisible(false);return}const timer=setTimeout(()=>setVisible(true),delay);return()=>clearTimeout(timer)},[failed,delay]);
 return Boolean(failed&&visible);
}

export function useAutomaticRecovery({enabled,retrying,request,normalDelay=60000}){
 const current=useRef(request),running=useRef(false);current.current=request;
 useEffect(()=>{
  if(!enabled)return;
  let cancelled=false,timer=null,attempt=0;
  const schedule=(delay,recovery=false)=>{if(!cancelled){clearTimeout(timer);const jittered=Math.round(delay*(.8+Math.random()*.4));timer=setTimeout(poll,recovery?Math.max(2000,Math.min(30000,jittered)):jittered)}};
  const poll=async()=>{
   if(cancelled)return;
   if(document.visibilityState==='hidden'){schedule(5000);return}
   if(running.current){schedule(1000);return}
   running.current=true;let healthy=false;
   try{healthy=(await current.current())===true}catch{}finally{running.current=false}
   if(cancelled)return;
   attempt=healthy?0:attempt+1;
   schedule(healthy?normalDelay:Math.min(30000,2000*2**Math.min(attempt-1,4)),!healthy);
  };
  const wake=()=>{if(document.visibilityState!=='hidden'){clearTimeout(timer);poll()}};
  schedule(retrying?2000:normalDelay,retrying);
  window.addEventListener('online',wake);document.addEventListener('visibilitychange',wake);
  return()=>{cancelled=true;clearTimeout(timer);window.removeEventListener('online',wake);document.removeEventListener('visibilitychange',wake)};
 },[enabled,retrying,normalDelay]);
}
