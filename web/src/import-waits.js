import {timestamp} from './activity-time';

function summarize(row){
 const {imports}=row;
 row.state=imports.some(w=>w.state==='RUNNING')?'RUNNING':
  imports.some(w=>w.state==='PAUSED')?'PAUSED':'COMPLETED';
 const progress={};
 for(const field of ['total','terminal','succeeded','failed','cancelled','blocked','unknown','paused','capacity_waiting']){
  progress[field]=imports.reduce((sum,w)=>sum+(w.progress[field]||0),0);
 }
 row.progress=progress;
 row.remaining_jobs=imports.flatMap(w=>w.remaining_jobs||[]);
 const start=Math.min(...imports.map(w=>timestamp(w.started_at)));
 const end=Math.max(...imports.map(w=>timestamp(w.ended_at)));
 row.duration_ms=row.state==='COMPLETED'&&end>=start?end-start:null;
}

// Only the display combines groups. Polling, confirmation and the execution graph keep their own IDs.
export function displayJobWaits(waits,drafts,threadId){
 const confirmed=new Map();
 for(const draft of drafts){
  if(threadId&&draft.thread_id===threadId&&draft.state==='CONFIRMED'&&draft.confirmed_group_id&&
    draft.origin_turn_id&&draft.jobs?.length&&draft.jobs.every(job=>job.adapter==='reference.import')){
   confirmed.set(draft.confirmed_group_id,draft);
  }
 }
 if(!confirmed.size)return waits;
 const byTurn=new Map(),rows=[];
 for(const wait of waits){
  const draft=confirmed.get(wait.group_id);
  if(!draft||draft.origin_turn_id!==wait.turn_id||draft.jobs.length!==wait.progress?.total){
   rows.push(wait);
   continue;
  }
  let row=byTurn.get(wait.turn_id);
  if(!row){
   row={id:'imports:'+wait.turn_id,turn_id:wait.turn_id,imports:[]};
   byTurn.set(wait.turn_id,row);
   rows.push(row);
  }
  row.imports.push({...wait,title:draft.public_title});
 }
 for(const row of byTurn.values())summarize(row);
 return rows;
}
