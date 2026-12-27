const {chromium}=require('playwright');
const assert=require('node:assert/strict');

async function run(browser,width){
 const page=await browser.newPage({viewport:{width,height:844}});
 const errors=[];
 page.on('pageerror',e=>errors.push(e.name));
 const thread={id:'render',harness:'codex',model:'gpt-6',title:'长会话',reasoning_level:'standard',
  updated_at:new Date().toISOString(),latest_turn_id:'t359',latest_turn_state:'COMPLETED'};
 const turns=Array.from({length:360},(_,i)=>({...thread,id:'t'+i,state:'COMPLETED',thread_id:thread.id}));
 const block='### 小标题\n\n- **项目** 内容 [链接](https://example.org)\n- 参数 `value`\n\n';
 const rows=turns.map((turn,i)=>({id:'i'+i,turn_id:turn.id,thread_id:thread.id,type:'agent_message',
  status:'completed',sequence:i+1,summary:'编号'+i+'号\n\n'+block.repeat(12),payload:{}}));
 await page.route('**/api/**',async route=>{
  const url=new URL(route.request().url()),path=url.pathname.split('/').pop();
  const slice=rows.filter(x=>x.sequence<(Number(url.searchParams.get('before'))||Infinity)).slice(-121);
  const data={
   session:{ready:true},harnesses:[{id:'codex',available:true,default_model:'gpt-6',
    models:[{id:'gpt-6',available:true,reasoning:[{id:'standard'}]}]}],
   threads:[thread],turns:{turns,page:{rows:slice,revisions:slice.map(x=>String(x.sequence).padStart(22,'a'))}},
   items:slice,controls:{files:[],pause:{},interactions:[]},
   panels:{groups:[],waits:[],mediaDrafts:[],mediaJobs:[],siteDrafts:[],siteJobs:[],sites:[]}
  }[path]||[];
  await route.fulfill({json:data});
 });
 await page.goto(process.env.TEST_BASE_URL||'http://127.0.0.1:28796/');
 if(width<700)await page.getByLabel('打开会话列表').click();
 await page.locator('.thread-select').first().click();
 await page.locator('.agent-copy').last().locator('h3').first().waitFor();
 await page.waitForFunction(()=>performance.getEntriesByName('conversation.markdown').length>0);
 const timings=await page.evaluate(()=>Object.fromEntries(['open','markdown'].map(key=>
  [key,Math.round(performance.getEntriesByName('conversation.'+key).at(-1).duration)])));
 for(const count of [240,360]){
  await page.locator('.older-messages').click();
  await page.waitForFunction(n=>document.querySelectorAll('.agent-copy').length===n,count);
 }
 const nodes=await page.evaluate(()=>document.querySelectorAll('*').length);
 assert.ok(nodes<5500,'offscreen Markdown should stay unmounted');
 await page.locator('.latest').click();
 await page.waitForFunction(()=>Math.abs(document.querySelector('.transcript').scrollTop)<2);
 assert.ok(await page.evaluate(()=>window.find('编号0号',false,false,true)));
 await page.waitForFunction(()=>document.querySelector('.transcript').scrollTop < -1000,null,{timeout:3000});
 assert.equal(await page.evaluate(()=>getSelection().toString()),'编号0号');
 await page.evaluate(()=>getSelection().removeAllRanges());
 await page.locator('.agent-copy').first().locator('h3').first().waitFor({timeout:5000});
 await page.locator('.latest').click();
 await page.locator('.agent-copy').last().locator('h3').first().waitFor();
 await page.waitForFunction(()=>performance.getEntriesByName('conversation.scroll-frame').length>0);
 assert.deepEqual(errors,[]);
 console.log({width,...timings,nodes,search:true});
 await page.close();
}

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
 try{for(const width of [1280,390])await run(browser,width)}
 finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
