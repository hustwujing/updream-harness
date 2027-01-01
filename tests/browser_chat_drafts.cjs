const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {createHash}=require('node:crypto');
const digest=data=>createHash('sha256').update(data).digest('hex');
const gate=()=>{let release;const wait=new Promise(resolve=>{release=resolve});return {release,wait}};

async function check(browser,width){
 const page=await browser.newPage({viewport:{width,height:850}});
 page.setDefaultTimeout(6500);
 let skillReads=0;
 const errors=[],sent=[],upload=gate(),started=gate(),failure=gate(),sending=gate();
 page.on('pageerror',error=>errors.push(error.message));
 const creating=gate(),created=gate(),accepted=gate(),fresh='d'.repeat(32);
 const a='a'.repeat(32),b='b'.repeat(32),now=new Date().toISOString();
 const common={harness:'codex',model:'gpt-5.6',reasoning_level:'standard',updated_at:now};
 const threads=[a,b].map((id,i)=>({...common,id,title:'Chat '+(i?'B':'A'),latest_turn_id:id,latest_turn_state:'COMPLETED'}));
 await page.route('**/api/**',async route=>{
  const req=route.request(),url=new URL(req.url()),path=url.pathname;
  const json=(value,status=200)=>route.fulfill({status,json:value});
  if(path.endsWith('/session'))return json({ready:true,authenticated:true,user:{id:'qa',username:'qa'}});
  if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',available:true,default_model:common.model,
   models:[{id:common.model,label:'GPT',available:true,reasoning:[{id:'standard',label:'standard'}]}]}]);
  if(path.endsWith('/threads')&&req.method()==='POST'){
   creating.release();await created.wait;
   const thread={...common,id:fresh,title:'Chat D'};
   threads.push(thread);return json(thread);
  }
  if(path.endsWith('/threads'))return json(url.searchParams.get('archived')==='true'?[]:threads);
  if(path.endsWith('/uploads/prepare')&&url.searchParams.get('digest')===digest('video-a')){
   return json({part_size:4,done:[],urls:{}});
  }
  if(path.endsWith('/uploads/part')){
   if(url.searchParams.get('number')==='1'){started.release();await upload.wait}
   return json({});
  }
  if(path.endsWith('/uploads/complete')){
   const sha256=url.searchParams.get('digest');
   return json({name:'clip.mp4',size:7,sha256,object_ref:'sha256:'+sha256,mime:'video/mp4'});
  }
  if(path.endsWith('/uploads/prepare'))return json({fallback:true});
  if(path.endsWith('/uploads')){
   const data=req.postDataBuffer(),sha256=digest(data);
   return json({name:'clip.mp4',size:data.length,sha256,object_ref:'sha256:'+sha256,mime:'video/mp4'});
  }
  if(path.endsWith('/turns')){
   const id=path.split('/').at(-2);
   if(req.method()==='POST'){
    const body=req.postDataJSON();
    sent.push([id,body.message,body.attachments.map(f=>f.sha256)]);
    if(id===fresh)accepted.release();
    if(id===a){sending.release();await failure.wait;return json({detail:'test_rejected'},409)}
    return json({...common,id:'c'.repeat(32),thread_id:id,state:'COMPLETED'});
   }
   return json([{...common,id,thread_id:id,state:'COMPLETED'}]);
  }
  if(path.endsWith('/user-skills')){skillReads++;return json({items:[]})}
  if(path.includes('/events'))return route.fulfill({contentType:'text/event-stream',body:''});
  return json([]);
 });
 await page.goto((process.env.TEST_BASE_URL||'http://127.0.0.1:24767/')+'?thread='+a);
 const input=page.locator('.composer textarea');
 async function switchTo(title){
  const menu=page.getByLabel('打开会话列表');
  if(await menu.isVisible())await menu.click();
  await page.locator('.thread-list button').filter({hasText:title}).first().click();
  await page.waitForFunction(title=>document.querySelector('.topbar h1')?.textContent===title&&
   !document.querySelector('.composer textarea')?.disabled,title);
 }
 const attach=value=>page.locator('.composer input[type=file]').setInputFiles({name:'clip.mp4',mimeType:'video/mp4',buffer:Buffer.from(value)});
 await input.fill('A draft');await attach('video-a');await started.wait;
 await switchTo('Chat B');
 assert.equal(await input.inputValue(),'','draft text crossed thread boundary');
 assert.equal(await page.locator('.attachments').count(),0);
 await input.fill('B draft');await attach('video-b');await page.locator('.attachments .succeeded').waitFor();
 upload.release();await switchTo('Chat A');
 assert.equal(await input.inputValue(),'A draft');
 await page.locator('.attachments .succeeded').waitFor();
 await input.press('Enter');await sending.wait;
 await switchTo('Chat B');failure.release();
 assert.equal(await input.inputValue(),'B draft');
 await input.press('Enter');
 await switchTo('Chat A');await page.locator('.composer-shell .interaction-error').waitFor();
 assert.equal(await input.inputValue(),'A draft');
 assert.equal(await page.locator('.attachments .succeeded').count(),1);
 assert.deepEqual(sent,[[a,'A draft',[digest('video-a')]],[b,'B draft',[digest('video-b')]]]);
 const menu=page.getByLabel('打开会话列表');
 if(await menu.isVisible())await menu.click();
 await page.locator('.new-thread').click();
 assert.equal(await input.inputValue(),'');
 assert.equal(await page.locator('.attachments').count(),0);
 await input.fill('D first');await input.press('Enter');await creating.wait;
 await input.fill('D second');await switchTo('Chat B');
 await input.fill('B next');created.release();await accepted.wait;
 assert.equal(await input.inputValue(),'B next');
 assert.equal(new URL(page.url()).searchParams.get('thread'),b);
 await switchTo('Chat D');assert.equal(await input.inputValue(),'D second');
 assert.deepEqual(sent.at(-1),[fresh,'D first',[]]);
 assert.equal(skillReads,1,'thread navigation must not reload the account catalog');
 assert.deepEqual(errors,[]);await page.close();
 console.log('isolated chat drafts',width);
}
(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox']});
 try{for(const width of [1280,390])await check(browser,width)}finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
