const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try {
  const page=await browser.newPage();
  const now=new Date().toISOString(),thread={id:'sample',title:'工具失败提示',harness:'codex',model:'gpt-6',reasoning_level:'standard',updated_at:now,latest_turn_id:'turn',latest_turn_state:'COMPLETED'};
  const turn={...thread,id:'turn',thread_id:thread.id,state:'COMPLETED'};
  const items=['request_invalid','job_child_network_denied','job_incompatible_runtime_requirements'].map((detail,i)=>({
   id:'step'+i,thread_id:thread.id,turn_id:turn.id,sequence:i+1,type:'tool',status:'failed',summary:'commandExecution',
   created_at:now,updated_at:now,payload:{name:'commandExecution',result:{exitCode:1,
    command:"/bin/bash -lc python\n"+"x".repeat(350),aggregatedOutput:JSON.stringify({detail})+'\nTraceback private'}}}));
  await page.route('**/api/**',route=>{
   const path=new URL(route.request().url()).pathname.split('/api/').pop();
   const data={'session':{ready:true,authenticated:false,authentication_required:false,user:null},
    'catalog/harnesses':[{id:'codex',label:'Codex',default_model:'gpt-6',models:[{id:'gpt-6',label:'GPT 6',available:true,reasoning:[{id:'standard',label:'标准'}]}]}],
    threads:[thread],'threads/sample/turns':[turn],'threads/sample/items':items};
   return route.fulfill({json:data[path]||[]});
  });
  for(const state of ['RUNNING','COMPLETED'])for(const width of [1440,390]){
   thread.latest_turn_state=turn.state=state;
   await page.setViewportSize({width,height:850});
   await page.goto((process.env.TEST_BASE_URL||'http://127.0.0.1:24778/')+'?thread=sample');
   if(state==='RUNNING'){
    const progress=page.getByLabel('查看执行进度',{exact:true});
    await progress.waitFor({timeout:5000});
    if(await progress.getAttribute('aria-expanded')!=='true')await progress.click();
   }
   const activity=page.locator('details.activity').first();
   await activity.waitFor();
   if(!await activity.evaluate(node=>node.open))await activity.locator(':scope > summary').click();
   const rows=page.locator('.activity-row .tool-failure');
   assert.equal(await rows.count(),3);
   assert.equal(await page.locator('.run-warning').count(),0);
   assert.match(await rows.nth(1).innerText(),/没有访问/);
   assert.match(await rows.nth(2).innerText(),/依赖/);
   const first=rows.first();
   assert.match(await first.innerText(),/参数校验未通过/);
   assert.equal(await first.locator('pre').isVisible(),false);
   await first.locator('summary').click();
   assert.match(await first.innerText(),/退出码 1/);
   assert.equal(await first.locator('pre').isVisible(),true);
   assert.doesNotMatch(await first.innerText(),/Traceback|private/);
   assert.ok(await first.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
   console.log(state,width,'passed');
  }
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
