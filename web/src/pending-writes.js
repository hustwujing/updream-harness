import {sha256} from 'js-sha256';

// This site also runs on HTTP where crypto.subtle may be unavailable.
const storageKey='sandbox-harness:pending-chat:v1';
const limit=16;
const validId=value=>typeof value==='string'&&/^[a-f0-9]{32}$/.test(value);
export function writeSignature(threadId,message,attachments,skills,settings){
 const {harness,model,reasoning_level}=settings;
 return sha256(JSON.stringify([threadId,message,attachments,skills,harness,model,reasoning_level]));
}

export function pendingChatWrites(){
 const entries=new Map();
 try{
  const saved=JSON.parse(sessionStorage.getItem(storageKey)||'[]');
  for(const [signature,attempt] of saved.slice(-limit)){
   if(/^[a-f0-9]{64}$/.test(signature)&&validId(attempt?.key)
     &&(attempt.turnId===null||validId(attempt.turnId))){
    entries.set(signature,{key:attempt.key,turnId:attempt.turnId});
   }
  }
 }catch{/* Storage may be disabled. Keep the in-memory retry path. */}
 function persist(){
  try{
   if(entries.size)sessionStorage.setItem(storageKey,JSON.stringify([...entries]));
   else sessionStorage.removeItem(storageKey);
  }catch{/* Keep this page usable when storage is full. */}
 }
 return {
  get:signature=>entries.get(signature),
  set(signature,attempt){
   entries.delete(signature);
   entries.set(signature,attempt);
   if(entries.size>limit)entries.delete(entries.keys().next().value);
   persist();
  },
  delete(signature){entries.delete(signature);persist()}
 };
}
