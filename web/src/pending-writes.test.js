import {afterEach,expect,it,vi} from 'vitest';
import {pendingChatWrites,writeSignature} from './pending-writes';

const key='a'.repeat(32);
const signature=(text,thread='thread')=>writeSignature(thread,text,[],[],{model:'test'});
afterEach(()=>vi.unstubAllGlobals());

it('retains only bounded retry identities until acknowledged',()=>{
 let saved=null;
 vi.stubGlobal('sessionStorage',{getItem:()=>saved,setItem:(_,value)=>{saved=value},removeItem:()=>{saved=null}});
 const writes=pendingChatWrites();
 for(let i=0;i<17;i++)writes.set(signature('private-'+i),{key,turnId:null});
 expect(saved).not.toContain('private');
 const restored=pendingChatWrites();
 expect(restored.get(signature('private-0'))).toBeUndefined();
 expect(restored.get(signature('private-16','other'))).toBeUndefined();
 expect(restored.get(signature('private-16'))).toEqual({key,turnId:null});
 restored.delete(signature('private-16'));
 expect(pendingChatWrites().get(signature('private-16'))).toBeUndefined();
});

it('ignores malformed targets and survives unavailable storage',()=>{
 vi.stubGlobal('sessionStorage',{getItem:()=>JSON.stringify([[signature('x'),{key,turnId:'../invalid'}]])});
 const writes=pendingChatWrites();
 expect(writes.get(signature('x'))).toBeUndefined();
 writes.set(signature('x'),{key,turnId:key});
 expect(writes.get(signature('x')).turnId).toBe(key);
 writes.delete(signature('x'));
 expect(writes.get(signature('x'))).toBeUndefined();
});
