const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  const page=await browser.newPage();
  const errors=[];
  page.on('pageerror',e=>errors.push(e.name));
  await page.addInitScript(()=>{window.EventSource=class{constructor(){window.stream=this}addEventListener(name,listener){this[name]=listener}close(){}}});
  const now=new Date().toISOString();
  const prompt='请分析一下最近三个月的销售数据，看看哪些渠道受季节变化影响最大。';
  const title='季度销售渠道分析';
  let thread,turn,submissions=0;
  await page.route('**/api/**',route=>{
   const r=route.request(),url=new URL(r.url()),path=url.pathname;
   const send=json=>route.fulfill({json});
   if(path.endsWith('/api/session'))return send({ready:true,authentication_required:false});
   if(path.endsWith('/api/catalog/harnesses'))return send([{id:'codex',label:'Codex',default_model:'gpt-6',models:[{id:'gpt-6',label:'GPT-6',reasoning:[{id:'standard',label:'标准'}]}]}]);
   if(path.endsWith('/api/threads')){
    if(r.method()==='GET')return send(thread?[thread]:[]);
    thread={...r.postDataJSON(),id:'thread',updated_at:now};
    assert.equal(thread.title,[...prompt].slice(0,24).join(''));
    return send(thread);
   }
   if(path.endsWith('/threads/thread/turns')){
    if(r.method()==='GET')return send(turn?[turn]:[]);
    submissions++;
    assert.equal(r.postDataJSON().message,prompt);
    turn={id:'turn',thread_id:thread.id,state:'RUNNING',harness:'codex',model:'gpt-6',updated_at:now};
    thread.latest_turn_id=turn.id;
    thread.latest_turn_state=turn.state;
    return send(turn);
   }
   if(path.endsWith('/items'))return send([{id:'m',turn_id:'turn',thread_id:'thread',sequence:1,type:'user_message',summary:prompt,status:'completed',payload:{}}]);
   return send([]);
  });
  await page.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:24982/');
  await page.locator('.composer textarea').fill(prompt);
  await page.getByRole('button',{name:'发送',exact:true}).click();
  await page.locator('.user-message').waitFor();
  await page.waitForFunction(()=>!!window.stream?.['item.updated']);
  thread.title=title;
  await page.evaluate(title=>window.stream['item.updated']({data:JSON.stringify({thread_title:title})}),title);
  await page.locator('.thread-select b',{hasText:title}).waitFor({timeout:1000});
  assert.equal(await page.locator('.topbar h1').textContent(),title);
  await page.reload();
  await page.getByLabel('搜索对话').fill('渠道');
  assert.equal(await page.locator('.thread-select b').textContent(),title);
  assert.equal(await page.locator('.user-message').textContent(),prompt);
  assert.equal(submissions,1);
  assert.deepEqual(errors,[]);
  console.log('Title fallback, refresh, search and reload passed');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
