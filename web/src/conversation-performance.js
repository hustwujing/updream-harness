// Local User Timing entries only. No thread identifiers, content or network calls.
const prefix='conversation.';
function sample(name,start,duration){
 try{
  const key=prefix+name;
  if(performance.getEntriesByName(key).length>=100)performance.clearMeasures(key);
  performance.measure(key,{start,duration});
 }catch{/* Unsupported User Timing must never block the conversation. */}
}

export function observeConversation(node,clicked){
 let paint,scrollFrame,observer,formatted;
 const since=clicked??performance.now();
 function markdown(){
  formatted=requestAnimationFrame(()=>{formatted=requestAnimationFrame(()=>{
   sample('markdown',since,performance.now()-since);
  })});
 }
 node.addEventListener('markdown-ready',markdown,{once:true});
 if(clicked!=null){
  paint=requestAnimationFrame(()=>{paint=requestAnimationFrame(()=>{
   sample('open',clicked,performance.now()-clicked);
  })});
 }
 if(globalThis.PerformanceObserver?.supportedEntryTypes?.includes('longtask')){
  observer=new PerformanceObserver(list=>{
   for(const entry of list.getEntries())if(entry.startTime>=since)sample('longtask',entry.startTime,entry.duration);
  });
  observer.observe({type:'longtask',buffered:true});
 }
 let previous=0,lastScroll=0;
 function tick(now){
  if(previous&&now>previous)sample('scroll-frame',previous,now-previous);
  previous=now;
  if(now-lastScroll<100)scrollFrame=requestAnimationFrame(tick);
  else{scrollFrame=null;previous=0}
 }
 function scroll(){
  lastScroll=performance.now();
  if(scrollFrame==null)scrollFrame=requestAnimationFrame(tick);
 }
 node.addEventListener('scroll',scroll,{passive:true});
 return()=>{
  observer?.disconnect();
  node.removeEventListener('markdown-ready',markdown);
  cancelAnimationFrame(formatted);
  cancelAnimationFrame(paint);
  cancelAnimationFrame(scrollFrame);
  node.removeEventListener('scroll',scroll);
 };
}

// Per EventSource, independent of model generation and network latency attribution.
export function streamTiming(){
 const start=performance.now();
 let previous=null,longest=0,disconnected=null,reconnections=0;
 return {
  text(){
   const now=performance.now();
   if(previous===null)sample('sse.first-text',start,now-start);
   else{
    const gap=now-previous;
    sample('sse.text-gap',previous,gap);
    if(gap>longest){longest=gap;sample('sse.max-gap',previous,gap)}
   }
   previous=now;
  },
  error(){disconnected??=performance.now()},
  open(){
   if(disconnected===null)return;
   sample('sse.reconnect',disconnected,performance.now()-disconnected);
   disconnected=null;
   reconnections++;
  },
  committed(received){sample('sse.commit',received,performance.now()-received)},
  summary(){return {reconnections,longest}}
 };
}

// One state update per frame. The timer covers background tabs where rAF is suspended.
export function frameBatch(flush){
 let frame=null,timer=null,received;
 function cancel(){
  if(frame!==null)cancelAnimationFrame(frame);
  clearTimeout(timer);frame=timer=null;
 }
 function send(){
  if(frame===null)return;
  cancel();flush(received);
 }
 return {
  schedule(){
   if(frame!==null)return;
   received=performance.now();
   frame=requestAnimationFrame(send);
   timer=setTimeout(send,120);
  },
  cancel
 };
}
