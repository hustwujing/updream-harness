const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:900},hasTouch:true});
  const errors=[],writes=[];
  page.setDefaultTimeout(5000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}close(){}}});
  const now=new Date().toISOString(),started=new Date(Date.now()-24000).toISOString();
  const thread={id:'split',title:'城市夜跑海报',harness:'codex',model:'gpt-6',reasoning_level:'standard',updated_at:now,latest_turn_id:'one',latest_turn_state:'RUNNING'};
  const turn={id:'one',thread_id:'split',harness:'codex',model:'gpt-6',state:'RUNNING',execution_stage:'harness',admitted_at:started,updated_at:now};
  const rows=[
   ['user_message','为城市夜跑设计海报，保留荧光绿跑道和城市的夜色。'],
   ['agent_message','我会先核对画幅和配色，再检查标题与背景的对比度。'],
   ['plan','模型请求',{model_request_id:'m1',model:'gpt-6',response_characters:2386,phase:'streaming'}],
   ['tool','bash',{detail:{description:'检查画面比例'}}],
   ['tool','bash',{detail:{description:'核对标题和背景的对比度'}}],
  ].map(([type,summary,payload],i)=>({id:'i'+i,type,summary,payload:payload||{},turn_id:'one',thread_id:'split',sequence:i+1,created_at:started,updated_at:now,status:i===4?'in_progress':'completed'}));
  await page.route('**/api/**',route=>{
   const req=route.request(),path=new URL(req.url()).pathname.split('/api/').pop();
   if(req.method()!=='GET'&&!path.endsWith('/read'))writes.push(path);
   const data={session:{ready:true},threads:[thread],'threads/split/turns':[turn],'threads/split/items':rows,
    'catalog/harnesses':[{id:'codex',label:'Codex',default_model:'gpt-6',models:[{id:'gpt-6',label:'GPT-6',reasoning:[{id:'standard',label:'标准'}]}]}]};
   return route.fulfill({json:data[path]||[]});
  });
  const base=process.env.TEST_BASE_URL||'http://127.0.0.1:24986/';
  const go=async()=>{await page.goto(base+'?thread=split');await page.locator('.agent-message').waitFor()};
  const divider=page.getByRole('separator'),panel=page.locator('#workspace'),chat=page.locator('.app>main'),draft=page.locator('.composer textarea');
  const snap=async name=>{
   if(!process.env.TEST_EVIDENCE_ROOT)return;
   fs.mkdirSync(process.env.TEST_EVIDENCE_ROOT,{recursive:true});
   await page.screenshot({path:process.env.TEST_EVIDENCE_ROOT+'/'+name+'.png'});
  };
  const width=async el=>Math.round((await el.boundingBox()).width);
  async function move(amount){
   const box=await divider.boundingBox(),x=box.x+box.width/2,y=box.y+box.height/2;
   await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(Math.max(0,x+amount),y,{steps:8});await page.mouse.up();
  }
  async function checkAlignment(fontSize){
   await page.evaluate(()=>document.fonts.ready);
   const metrics=await panel.locator('.run-label').evaluate(el=>{
    const icon=el.firstElementChild.getBoundingClientRect();
    const text=el.querySelector('span').getBoundingClientRect();
    return {gap:text.left-icon.right,offset:text.top+text.height/2-icon.top-icon.height/2,
      size:parseFloat(getComputedStyle(el).fontSize)};
   });
   assert.equal(metrics.gap,6);
   assert.ok(Math.abs(metrics.offset)<0.5,JSON.stringify(metrics));
   assert.equal(metrics.size,fontSize);
   assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  }
  turn.state='COMPLETED';
  await go();
  await panel.waitFor();
  await checkAlignment(15);
  await page.getByRole('button',{name:'收起工作区'}).click();
  await panel.waitFor({state:'hidden'});
  turn.state='RUNNING';
  await go();
  assert.equal(await panel.isVisible(),false);
  await page.getByLabel('查看执行进度',{exact:true}).click();
  await panel.waitFor();
  await go();
  await page.locator('.workspace-progress .activity').waitFor();
  assert.equal(await chat.locator('.run-panel').count(),0);
  await draft.fill('草稿保持不变');
  const start=await width(panel),initial=await width(chat);
  assert.equal(start,328);
  await checkAlignment(15);
  await snap('workspace-default');
  await move(100);
  assert.equal(await width(panel),304);
  await checkAlignment(15);
  await divider.dblclick();
  await move(-160);
  assert.equal(await width(panel),start+160);assert.equal(await width(chat),initial-160);
  await snap('workspace-wide');
  await page.getByTitle('专注阅读').click();
  assert.ok(await width(chat)>initial);
  await page.getByTitle('退出专注').click();
  await page.getByRole('button',{name:'收起工作区'}).click();
  await page.getByLabel('查看执行进度',{exact:true}).click();
  assert.equal(await width(panel),start+160);
  assert.equal(await draft.inputValue(),'草稿保持不变');
  await page.reload();await divider.waitFor();
  assert.equal(await width(panel),start+160);
  await divider.press('ArrowRight');assert.equal(await width(panel),start+148);
  await move(-900);assert.ok(await width(chat)>=466);
  await divider.dblclick();assert.equal(await width(panel),start);
  for(const w of [1180,1081,1024,821]){
   await page.setViewportSize({width:w,height:820});
   await page.waitForTimeout(100);
   assert.ok(await width(chat)>=466);
   assert.ok(await chat.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  }
  await page.setViewportSize({width:390,height:844});await go();
  await panel.waitFor({state:'hidden'});
  await snap('workspace-phone');
  await page.getByLabel('查看执行进度',{exact:true}).click();
  await page.locator('.sheet-grip').waitFor();
  const before=(await panel.boundingBox()).height,grip=await divider.boundingBox();
  const session=await page.context().newCDPSession(page);
  for(const [type,dy] of [['touchStart',0],['touchMove',100],['touchEnd',100]]){
   await session.send('Input.dispatchTouchEvent',{type,touchPoints:type==='touchEnd'?[]:[{id:1,x:190,y:grip.y+13+dy}]});
  }
  await page.waitForTimeout(100);
  assert.ok(Math.abs((await panel.boundingBox()).height-before+100)<3);
  await checkAlignment(16);
  await snap('workspace-sheet');
  await page.keyboard.press('Escape');await panel.waitFor({state:'hidden'});
  await page.setViewportSize({width:320,height:700});
  assert.ok(await chat.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
  console.log('workspace: pointer, keyboard, bounds, reset, reload, draft, focus and touch passed');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
