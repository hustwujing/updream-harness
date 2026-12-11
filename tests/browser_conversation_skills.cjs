const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');

(async()=>{let browser;try{
 browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:1280,height:800}}),errors=[];
 page.on('pageerror',value=>errors.push(value.message));
 const threadId='1'.repeat(32),turnId='2'.repeat(32),artifactId='3'.repeat(32),now=new Date().toISOString();
 let skillDeleted=false,draftDeleted=false;
 const thread={id:threadId,title:'对话 Skill',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',latest_turn_id:turnId,latest_turn_state:'COMPLETED',updated_at:now};
 const skill={id:'4'.repeat(32),slug:'conversation-python',name:'Conversation Python',description:'Adapt Python',state:'ACTIVE',default_enabled:true,active_version:1,updated_at:now};
 const draft={id:'5'.repeat(32),slug:'draft-skill',name:'Draft Skill',description:'Unpublished draft',state:'ACTIVE',default_enabled:false,active_version:null,updated_at:now};
 await page.route('**/api/**',route=>{const request=route.request(),url=new URL(request.url()),pathname=url.pathname,method=request.method(),json=(value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
  if(pathname.endsWith('/api/session'))return json({ready:true,ingress:'direct',authenticated:true,user:{id:'user',username:'skill.user',avatar_version:0}});
  if(pathname.endsWith('/api/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT-5.6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(pathname.endsWith('/api/user-skills'))return json({items:[...(skillDeleted?[]:[skill]),...(draftDeleted?[]:[draft])]});
  if(pathname.endsWith(`/api/user-skills/${skill.id}`)&&method==='DELETE'){
   skillDeleted=true;
   return json({deleted:true,recoverable:true},202);
  }
  if(pathname.endsWith(`/api/user-skills/${draft.id}`)&&method==='DELETE'){
   draftDeleted=true;
   return json({deleted:true,recoverable:true},202);
  }
  if(pathname.endsWith(`/api/artifacts/${artifactId}/install-user-skill`)&&method==='POST')return json({...skill,active_version:2,replayed:false},201);
  if(pathname.endsWith(`/api/threads/${threadId}/turns`))return json([{id:turnId,thread_id:threadId,state:'COMPLETED',harness:'codex',model:'gpt-5.6',reasoning_level:'standard',created_at:now,updated_at:now}]);
  if(pathname.endsWith(`/api/threads/${threadId}/items`))return json([{id:'u',thread_id:threadId,turn_id:turnId,sequence:1,type:'user_message',status:'completed',summary:'帮我创建 Skill',payload:{}},{id:'a',thread_id:threadId,turn_id:turnId,sequence:2,type:'agent_message',status:'completed',summary:'Skill 已准备好。',payload:{}},{id:'f',thread_id:threadId,turn_id:turnId,sequence:3,type:'artifact',status:'completed',summary:'conversation-python.skill.zip',payload:{artifact_id:artifactId,mime:'application/zip',size:1024}}]);
  if(pathname.endsWith(`/api/threads/${threadId}/pause`))return json({state:'RUNNING'});
  if(pathname.endsWith(`/api/threads/${threadId}/read`))return json({read_turn_id:turnId});
  if(pathname.endsWith('/api/threads'))return json([thread]);
  if(pathname.includes(`/api/threads/${threadId}/`))return json([]);
  return json([]);
 });
 await page.goto((process.env.TEST_BASE_URL||'http://127.0.0.1:24767/')+`?thread=${threadId}`);
 const save=page.getByRole('button',{name:'保存到我的 Skill'});await save.waitFor();await save.click();
 await page.getByText(/已保存 Conversation Python · v2/).waitFor();
 await page.getByLabel('选择个人 Skill').click();
 const choice=page.getByRole('checkbox',{name:/Conversation Python/});await choice.check();
 assert.equal(await choice.isChecked(),true);
 await page.screenshot({path:path.join(process.cwd(),'.data/conversation-skills-desktop.png')});
 await page.setViewportSize({width:390,height:844});
 await page.waitForTimeout(300);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
 assert.ok(await page.getByRole('button',{name:'已保存'}).isVisible());
 await page.screenshot({path:path.join(process.cwd(),'.data/conversation-skills-mobile.png'),fullPage:true});
 await page.reload();
 await page.waitForSelector('.new-thread');
 await page.getByLabel('选择个人 Skill').click();
 page.once('dialog',dialog=>dialog.accept());
 await page.getByRole('button',{name:'删除 Conversation Python'}).click();
 await page.getByRole('button',{name:'删除 Conversation Python'}).waitFor({state:'detached'});
 assert.equal(skillDeleted,true);
 assert.equal(await page.getByRole('checkbox',{name:/Draft Skill/}).isDisabled(),true);
 page.once('dialog',dialog=>dialog.accept());
 await page.getByRole('button',{name:'删除 Draft Skill'}).click();
 await page.waitForFunction(()=>!document.querySelector('.composer-skill-entry'));
 assert.equal(draftDeleted,true);
 assert.equal(await page.getByLabel('选择个人 Skill').count(),0);
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({passed:true,artifact_install:true,skill_context_picker:true,chat_skill_delete:true,mobile:true,no_overflow:true}));
}finally{await browser?.close()}})().catch(error=>{console.error(error);process.exit(1)});
