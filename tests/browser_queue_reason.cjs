const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  const page=await browser.newPage(),errors=[];
  page.setDefaultTimeout(6500);
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{window.EventSource=class{
   constructor(){window.live=this}
   addEventListener(name,fn){this[name]=fn}
   close(){}
  }});
  const now=new Date().toISOString();
  const thread={id:'queue',title:'会话并发测试',harness:'codex',model:'gpt-6',reasoning_level:'standard',
   updated_at:now,latest_turn_id:'q1',latest_turn_state:'QUEUED'};
  const turn={id:'q1',thread_id:thread.id,state:'QUEUED',execution_stage:'queued',created_at:now,
   updated_at:now,queue_owner_limit:3,queue_reason:'owner_limit'};
  await page.route('**/api/**',route=>{
   const path=new URL(route.request().url()).pathname.split('/api/').pop();
   const routes={session:{ready:true,authentication_required:false},threads:[thread],
    'catalog/harnesses':[{id:'codex',label:'Codex',default_model:'gpt-6',models:[{id:'gpt-6',label:'GPT-6',
     reasoning:[{id:'standard',label:'标准'}]}]}],
    'threads/queue/turns':[turn],'threads/queue/items':[{id:'message',type:'user_message',status:'completed',
     turn_id:turn.id,thread_id:thread.id,summary:'开始',payload:{},sequence:1,created_at:now,updated_at:now}]};
   return route.fulfill({json:routes[path]||[]});
  });
  const base=process.env.TEST_BASE_URL||'http://127.0.0.1:24989/';
  for(const width of [1280,390]){
   await page.setViewportSize({width,height:820});
   turn.queue_reason='owner_limit';
   await page.goto(base+'?thread=queue');
   const progress=page.locator('.status-chip');
   await progress.filter({hasText:'等待其他会话完成（并发上限 3）'}).waitFor();
   assert.ok(await progress.locator('span[title]').evaluate(n=>n.clientWidth>=n.scrollWidth),'queue label must be readable');
   assert.doesNotMatch(await page.locator('.topbar').innerText(),/等待沙箱/);
   turn.queue_reason='sandbox_capacity';
   await progress.filter({hasText:'等待沙箱资源'}).waitFor();
   await page.evaluate(()=>window.live.state({lastEventId:'12',data:JSON.stringify({state:'RESTORING',environment_phase:'allocating_sandbox'})}));
   await progress.filter({hasText:'领取并启动沙箱'}).waitFor();
   assert.ok(await page.locator('main').evaluate(n=>n.scrollWidth<=n.clientWidth+1));
  }
  assert.deepEqual(errors,[]);
  console.log('Queue reason updates and allocation transition passed on desktop and mobile');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
