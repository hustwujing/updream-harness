const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{
  const page=await browser.newPage(),errors=[];
  page.on('pageerror',e=>errors.push(e.name));
  const now=new Date().toISOString(),thread={id:'history',title:'长会话',harness:'codex',model:'gpt-6',reasoning_level:'standard',latest_turn_id:'turn',latest_turn_state:'COMPLETED',updated_at:now};
  const turns=[{...thread,id:'turn',thread_id:thread.id,state:'COMPLETED'}];
  const items=Array.from({length:1908},(_,i)=>({id:'i'+i,thread_id:thread.id,turn_id:'turn',sequence:i+1,type:i===1907?'user_message':'tool',summary:i===1907?'最近一条':'Bash',status:'completed',payload:{},created_at:now,updated_at:now}));
  let requests=0,optionalDone=false;
  await page.route('**/api/**',async route=>{
   const url=new URL(route.request().url()),path=url.pathname;
   const reply=data=>route.fulfill({contentType:'application/json',body:JSON.stringify(data)});
   if(path.endsWith('/session'))return reply({ready:true});
   if(path.endsWith('/catalog/harnesses'))return reply([{id:'codex',label:'Codex',available:true,default_model:'gpt-6',models:[{id:'gpt-6',available:true,reasoning:[{id:'standard'}]}]}]);
   if(path.endsWith('/threads'))return reply([thread]);
   if(path.endsWith('/turns'))return reply(turns);
   if(path.endsWith('/items')){
    requests++;
    const q=url.searchParams,limit=Number(q.get('limit')),after=Number(q.get('after')),before=Number(q.get('before'))||Infinity;
    const list=items.filter(i=>i.sequence>after&&i.sequence<before);
    return reply(q.get('latest')==='true'?list.slice(-limit):list.slice(0,limit));
   }
   if(path.endsWith('/sites/jobs')){
    await new Promise(r=>setTimeout(r,2000));optionalDone=true;
   }
   return reply([]);
  });
  await page.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:28795/');
  const button=page.locator('.thread-select').first();
  await button.waitFor();
  const start=Date.now();
  await button.click();
  await page.getByText('最近一条',{exact:true}).waitFor();
  console.log({elapsedMs:Date.now()-start,requests,optionalDone});
  if(!process.env.BASELINE){
   assert.equal(requests,1);
   assert.equal(optionalDone,false);
   const olderStart=Date.now();
   await page.getByText('加载更早的消息').click();
   await page.getByText('239 个执行步骤',{exact:true}).waitFor({timeout:3000});
   console.log({olderMs:Date.now()-olderStart,requests,optionalDone});
   assert.equal(requests,2);
   assert.equal(optionalDone,false);
   assert.equal(await page.locator('.activity-row').count(),8);
   const activity=page.locator('details.activity');
   if(!await activity.evaluate(node=>node.open))await activity.locator(':scope > summary').click();
   await page.locator('.activity-history > summary').click();
   await page.waitForFunction(()=>document.querySelectorAll('.activity-row').length===239);
   assert.equal(await page.getByText('最近一条',{exact:true}).count(),1);
  }
  assert.deepEqual(errors,[]);
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
