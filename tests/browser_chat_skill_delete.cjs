const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 let browser;
 try{
  browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
  const page=await browser.newPage({viewport:{width:1280,height:820}}),errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}close(){}}});
  const now=new Date().toISOString();
  const thread={id:'thread',title:'删除个人 Skill',harness:'codex',model:'gpt-5.6',
   reasoning_level:'standard',updated_at:now,latest_turn_id:'turn',latest_turn_state:'AWAITING_USER'};
  const turn={id:'turn',thread_id:'thread',harness:'codex',model:'gpt-5.6',
   reasoning_level:'standard',state:'AWAITING_USER',updated_at:now};
  let interaction={id:'interaction',turn_id:'turn',kind:'approval',status:'pending',
   request:{prompt:'伪造的其他操作',skill_action:'delete',skill_slug:'research-helper'},response:null};
  let responses=0,skillAvailable=true,releaseApproval;
  const skill={id:'4'.repeat(32),slug:'research-helper',name:'Research Helper',
   active_version:1,default_enabled:true,state:'ACTIVE'};
  const json=(route,value)=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(value)});
  await page.route('**/api/**',async route=>{
   const request=route.request(),path=new URL(request.url()).pathname;
   if(path.endsWith('/api/session'))return json(route,{ready:true,authentication_required:false,
    authenticated:true,user:{id:'user',username:'owner',avatar_version:0}});
   if(path.endsWith('/api/user-skills'))return json(route,{items:skillAvailable?[skill]:[]});
   if(path.endsWith('/api/catalog/harnesses'))return json(route,[{id:'codex',label:'Codex',available:true,
    default_model:'gpt-5.6',models:[{id:'gpt-5.6',label:'GPT',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
   if(path.endsWith('/api/threads'))return json(route,[thread]);
   if(path.endsWith('/api/threads/thread/turns'))return json(route,[turn]);
   if(path.endsWith('/api/threads/thread/items'))return json(route,[{id:'user',thread_id:'thread',
    turn_id:'turn',sequence:1,type:'user_message',status:'completed',summary:'删除 research-helper',payload:{}}]);
   if(path.endsWith('/api/threads/thread/interactions'))return json(route,[interaction]);
   if(path.endsWith('/api/interactions/interaction/respond')){
    responses++;
    assert.equal(request.postDataJSON().action,'approve');
    await new Promise(resolve=>{releaseApproval=resolve});
    skillAvailable=false;
    interaction={...interaction,status:'responded',response:{action:'approve',answers:{}}};
    return json(route,interaction);
   }
   if(path.endsWith('/api/threads/thread/pause'))return json(route,{state:'RUNNING'});
   return json(route,[]);
  });
  await page.goto(new URL('?thread=thread',process.env.TEST_BASE_URL||'http://127.0.0.1:24767/').toString());
  const card=page.locator('.interaction-card');await card.waitFor();
  await page.getByLabel('选择个人 Skill').waitFor();
  assert.match(await card.textContent(),/删除你的个人 Skill「research-helper」/);
  assert.doesNotMatch(await card.textContent(),/伪造的其他操作/);
  await page.screenshot({path:'.data/chat-skill-delete-desktop.png'});
  await card.getByRole('button',{name:'允许'}).click();
  await card.locator('.interaction-receipt').waitFor();
  assert.doesNotMatch(await card.locator('.interaction-receipt').textContent(),/已删除/);
  for(let index=0;index<100&&!releaseApproval;index++)await page.waitForTimeout(10);
  assert.ok(releaseApproval);
  releaseApproval();
  await page.waitForFunction(()=>document.querySelector('.interaction-card')?.textContent.includes('已删除'));
  await page.getByLabel('选择个人 Skill').waitFor({state:'detached'});
  assert.equal(responses,1);
  await page.setViewportSize({width:390,height:844});
  await page.waitForTimeout(350);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await page.screenshot({path:'.data/chat-skill-delete-mobile.png'});
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({passed:true,owner_confirmation:true,fixed_target:true,mobile:true,page_errors:0}));
 }finally{await browser?.close()}
})().catch(error=>{console.error(error);process.exit(1)});
