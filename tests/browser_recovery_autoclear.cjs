const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{
  for(const width of [1280,390]){
   const page=await browser.newPage({viewport:{width,height:850}}),errors=[];
   page.on('pageerror',error=>errors.push(error.message));
   await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}close(){}}});
   await page.clock.install();
   const now=new Date().toISOString();
   const thread={id:'idle-recovery',title:'自动恢复测试',harness:'codex',model:'gpt-6',reasoning_level:'standard',updated_at:now,latest_turn_id:'idle-turn',latest_turn_state:'COMPLETED'};
   let catalogFailure=false,workspaceFailure=false,catalogCalls=0,workspaceCalls=0;
   const reply=(route,body,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
   await page.route('**/api/**',route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith('/session'))return reply(route,{ready:true,authentication_required:false,authenticated:false,user:null});
    if(path.endsWith('/catalog/harnesses')){
     catalogCalls++;
     return catalogFailure?reply(route,{detail:'unavailable'},503):reply(route,[{id:'codex',label:'Codex',available:true,default_model:'gpt-6',inventory:{status:'fresh',stale:false},models:[{id:'gpt-6',label:'GPT 6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}]);
    }
    if(path.endsWith('/threads'))return reply(route,[thread]);
    if(path.endsWith('/turns')){
     workspaceCalls++;
     return workspaceFailure?reply(route,{detail:'unavailable'},503):reply(route,[{id:'idle-turn',thread_id:thread.id,harness:'codex',model:'gpt-6',state:'COMPLETED',updated_at:now}]);
    }
    if(path.endsWith('/pause'))return reply(route,{state:'RUNNING',generation:0});
    return reply(route,[]);
   });
   await page.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:24871/');
   if(width<768)await page.locator('.topbar button.mobile-only').click();
   await page.locator('.thread-select').first().click();
   await page.getByLabel('模型',{exact:true}).waitFor();
   await page.clock.pauseAt(new Date(Date.now()+1000));
   const tick=async(seconds)=>{for(let i=0;i<seconds;i++){await page.clock.runFor(1000);await new Promise(resolve=>setTimeout(resolve,15))}};
   const wake=()=>page.evaluate(()=>window.dispatchEvent(new Event('online')));

   catalogFailure=true;await wake();await tick(2);
   assert.equal(await page.locator('.catalog-stale').count(),0,'short catalog outage stays silent');
   catalogFailure=false;await tick(8);
   assert.equal(await page.locator('.catalog-stale').count(),0);

   catalogFailure=true;await wake();await tick(34);
   assert.equal(await page.locator('.catalog-stale').count(),1,'persistent catalog failure is visible');
   const beforeCatalog=catalogCalls;catalogFailure=false;await tick(35);
   assert.equal(await page.locator('.catalog-stale').count(),0,'catalog retry clears warning without a click');
   assert(catalogCalls>beforeCatalog&&catalogCalls<20,'catalog retries stay bounded');
   assert.equal(await page.getByLabel('模型',{exact:true}).inputValue(),'gpt-6');

   workspaceFailure=true;thread.latest_turn_state='RUNNING';await tick(12);
   assert.equal(await page.locator('.workspace-stale').count(),0,'short workspace outage stays silent');
   workspaceFailure=false;thread.latest_turn_state='COMPLETED';await tick(18);
   assert.equal(await page.locator('.workspace-stale').count(),0);
   assert.equal(await page.locator('.composer textarea').isDisabled(),false);

   workspaceFailure=true;thread.latest_turn_state='RUNNING';await tick(45);
   assert.equal(await page.locator('.workspace-stale').count(),1,'persistent workspace failure is visible');
   const beforeWorkspace=workspaceCalls;workspaceFailure=false;thread.latest_turn_state='COMPLETED';await tick(35);
   assert.equal(await page.locator('.workspace-stale').count(),0,'idle workspace recovers with unchanged durable Turn');
   assert(workspaceCalls>beforeWorkspace&&workspaceCalls<25,'workspace retries stay bounded');
   assert.equal(await page.locator('.composer textarea').isDisabled(),false);
   assert.deepEqual(errors,[]);
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   console.log(JSON.stringify({width,passed:true,transient_silent:true,persistent_visible:true,automatic_clear:true,idle_recovery:true,bounded_retries:true,catalogCalls,workspaceCalls}));
   await page.close();
  }
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
