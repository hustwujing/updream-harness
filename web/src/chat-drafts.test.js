import {expect,it,vi} from 'vitest';
import {createChatDrafts} from './chat-drafts';

it('retains inactive uploads and isolates all draft fields within this tab',()=>{
 const drafts=createChatDrafts(),a=drafts.get('a'),b=drafts.get('b'),notify=vi.fn();
 const unsubscribe=b.subscribe(notify);
 a.setText('first');
 a.setWaitFor('turn');
 a.setSubmitting(true);
 a.setSelectedSkills(['skill']);
 a.setRejection({count:1});
 a.setError('failed');
 a.setFiles([{id:'old'}]);
 a.reservedNames.set('old',{name:'clip.mp4'});
 expect(b.read()).toEqual({text:'',files:[],waitFor:null,submitting:false,selectedSkills:[],rejection:null,error:''});
 expect(b.reservedNames.size).toBe(0);
 expect(notify).not.toHaveBeenCalled();
 expect(a.schedule).toBe(b.schedule);
 expect(drafts.get('a').read().text).toBe('first');
 drafts.remove('a');
 expect(a.reservedNames.size).toBe(0);
 expect(drafts.get('a').read().files).toEqual([]);
 unsubscribe();
});

it('a pending create cannot take over another new conversation',()=>{
 const drafts=createChatDrafts(),first=drafts.get();
 first.setSubmitting(true);
 first.setText('typed during send');
 drafts.newConversation();
 const second=drafts.get();
 second.setText('another conversation');
 drafts.bind(first,'created');
 first.setText(current=>'restored '+current);
 expect(drafts.get('created').read().text).toBe('restored typed during send');
 expect(drafts.get().read().text).toBe('another conversation');
});
