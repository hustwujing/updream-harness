import {uploadQueue} from './attachment-names';

// Keep File objects in this tab only. An async callback retains its originating
// draft even when the composer is unmounted or another thread becomes active.
function createDraft(key,schedule){
 let snapshot={text:'',files:[],selectedSkills:[],submitting:false,error:'',rejection:null,waitFor:null};
 const listeners=new Set();
 const reservedNames=new Map();
 function setter(field){
  return update=>{
   const value=typeof update==='function'?update(snapshot[field]):update;
   if(Object.is(value,snapshot[field]))return;
   snapshot={...snapshot,[field]:value};
   for(const notify of listeners)notify();
  };
 }
 return {
  key,schedule,reservedNames,
  subscribe(notify){listeners.add(notify);return ()=>listeners.delete(notify)},
  read:()=>snapshot,
  setText:setter('text'),setFiles:setter('files'),setSelectedSkills:setter('selectedSkills'),
  setSubmitting:setter('submitting'),setError:setter('error'),setRejection:setter('rejection'),
  setWaitFor:setter('waitFor')
 };
}

export function createChatDrafts(){
 const entries=new Map(),schedule=uploadQueue();
 let serial=0;
 return {
  get(id=null){
   if(!entries.has(id))entries.set(id,createDraft(++serial,schedule));
   return entries.get(id);
  },
  // Move the entire draft, including text typed while createThread was pending.
  bind(draft,id){
   if(entries.get(null)===draft)entries.delete(null);
   entries.set(id,draft);
  },
  remove(id){
   entries.get(id)?.reservedNames.clear();
   entries.delete(id);
  },
  newConversation(){
   // A pending create owns its snapshot until the server returns the thread ID.
   if(entries.get(null)?.read().submitting)entries.delete(null);
   else this.remove(null);
  }
 };
}
