const {chromium}=require('playwright');
const assert=require('node:assert/strict');

async function check(browser,width){
 const page=await browser.newPage({viewport:{width,height:844}});
 page.setDefaultTimeout(8000);
 const errors=[];
 page.on('pageerror',error=>errors.push(error.name));
 const now=new Date().toISOString();
 const thread={id:'imports',title:'双人短片拍摄计划',harness:'codex',model:'gpt-6',
  reasoning_level:'standard',updated_at:now,latest_turn_id:'a',latest_turn_state:'COMPLETED'};
 const drafts=Array.from({length:11},(_,i)=>({id:'draft'+i,confirmed_group_id:'group'+i,
  state:'CONFIRMED',thread_id:thread.id,origin_turn_id:'a',public_title:'导入 双人短片 · 素材 '+(i+1),
  jobs:[{adapter:'reference.import'}]}));
 let phase='running';
 await page.route('**/api/**',route=>{
  const path=new URL(route.request().url()).pathname;
  const json=data=>route.fulfill({status:200,json:data});
  if(path.endsWith('/session'))return json({ready:true,authentication_required:false,authenticated:false});
  if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',default_model:'gpt-6',
   models:[{id:'gpt-6',available:true,label:'GPT 6',reasoning:[{id:'standard',label:'标准'}]}]}]);
  if(path.endsWith('/threads'))return json([thread]);
  if(path.endsWith('/turns'))return json([{...thread,id:'a',thread_id:thread.id,state:'COMPLETED'}]);
  if(path.endsWith('/items'))return json(['user_message','agent_message'].map((type,i)=>({
   id:'item-'+i,turn_id:'a',thread_id:thread.id,sequence:i+1,type,status:'completed',
   summary:i?'第 05 镜已定稿，继续制作 48 秒、10 镜完整版。':'继续制作短片',created_at:now,updated_at:now,payload:{}})));
  if(path.endsWith('/job-group-drafts'))return json(drafts);
  if(path.endsWith('/job-waits'))return json(drafts.map(({confirmed_group_id:id},i)=>{
   const done=i!==10||phase!=='running',failed=i===10&&phase==='failed';
   return {id:'wait:'+id,group_id:id,turn_id:'a',state:done?'COMPLETED':'RUNNING',
    started_at:'2027-01-02T21:56:26.503Z',ended_at:done?'2027-01-02T21:56:33.249Z':null,
    progress:{total:1,terminal:+done,succeeded:+(done&&!failed),failed:+failed}};
  }));
  return json([]);
 });
 const url=new URL('?thread=imports',process.env.TEST_BASE_URL||'http://127.0.0.1:24767/');
 await page.goto(url.href);
 const row=page.locator('.import-wait'),summary=row.locator('summary');
 await summary.filter({hasText:'正在导入素材 · 10/11'}).waitFor();
 assert.equal(await page.locator('.job-wait-step').count(),1);
 await summary.click();
 phase='completed';
 await summary.filter({hasText:'素材导入完成 · 11/11'}).waitFor();
 assert.match(await summary.innerText(),/耗时 7 秒/);
 assert.equal(await row.locator('li:visible').count(),11);
 assert.match(await row.locator('li').last().innerText(),/素材 11/);
 assert.ok(await row.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
 await summary.click();
 assert.equal(await row.locator('li:visible').count(),0);
 assert.match(await summary.innerText(),/展开/);
 assert.ok(await summary.evaluate(el=>Math.abs(el.querySelector('b').getBoundingClientRect().top-
  el.querySelector('.import-toggle').getBoundingClientRect().top)<6));
 if(process.env.TEST_EVIDENCE_ROOT)await row.screenshot({path:process.env.TEST_EVIDENCE_ROOT+'/imports-'+width+'.png'});
 phase='failed';
 await page.reload();
 await summary.filter({hasText:'1 失败'}).waitFor();
 assert.doesNotMatch(await summary.innerText(),/素材导入完成/);
 await summary.focus();await page.keyboard.press('Enter');
 assert.equal(await row.locator('li.has-issue:visible').count(),1);
 assert.match(await row.locator('li.has-issue').innerText(),/素材 11/);
 assert.deepEqual(errors,[]);
 await page.close();
 console.log(width,'import summary, live update, details and failure passed');
}

(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox']});
 try{for(const width of [1280,390])await check(browser,width)}
 finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
