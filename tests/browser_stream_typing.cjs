const {chromium}=require('playwright');
const assert=require('node:assert/strict');

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],ignoreDefaultArgs:['--disable-dev-shm-usage']});
 try{
  for(const width of [390,1280]){
   const page=await browser.newPage({viewport:{width,height:844},isMobile:width<700,hasTouch:width<700});
   const cpu=await page.context().newCDPSession(page);await cpu.send('Emulation.setCPUThrottlingRate',{rate:4});
   const errors=[];page.on('pageerror',error=>errors.push(error.name));
   await page.addInitScript(()=>{
     window.EventSource=class{
     constructor(){this.events={};window.stream=this}
     addEventListener(name,fn){this.events[name]=fn}
     close(){}
    };
   });
   const now=new Date().toISOString(),thread={id:'follow',title:'长会话',harness:'codex',model:'gpt-6',
    reasoning_level:'standard',updated_at:now,latest_turn_id:'t69',latest_turn_state:'RUNNING'};
   const turns=Array.from({length:70},(_,i)=>({...thread,id:'t'+i,thread_id:thread.id,state:i===69?'RUNNING':'COMPLETED'}));
   const items=turns.map((t,i)=>({id:'m'+i,turn_id:t.id,thread_id:thread.id,sequence:i+1,type:'agent_message',
    status:i===69?'in_progress':'completed',summary:'第'+i+'轮。'+'长会话的历史内容。'.repeat(22),
    payload:{_execution_id:'e'+i,_runtime_sequence:1},created_at:now,updated_at:now}));
   items.forEach(item=>item.summary=('### 测试段落\n\n- **项目** 内容 [链接](https://example.org)\n- 参数 `value`\n\n').repeat(16));
   items.at(-1).summary=items.at(-1).summary.repeat(5);
   items.push({...items.at(-1),id:'round',type:'plan',sequence:71,payload:{model_request_id:'active',phase:'streaming',model:'gpt-6',response_characters:0,output_characters:0}});
   const prompt={...items[69],id:'prompt',type:'user_message',status:'completed',summary:'测试',payload:{}};
   items[69].sequence=71;items[70].sequence=72;
   let receivedReply=false;
   await page.route('**/api/**',route=>{
    const path=new URL(route.request().url()).pathname;
    const json=data=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(data)});
    if(path.endsWith('/session'))return json({ready:true,authentication_required:false,authenticated:false,user:null});
    if(path.endsWith('/catalog/harnesses'))return json([{id:'codex',label:'Codex',default_model:'gpt-6',models:[
     {id:'gpt-6',available:true,label:'GPT 6',reasoning:[{id:'standard',label:'标准'}]}]}]);
    if(path.endsWith('/threads'))return json([thread,...Array.from({length:45},(_,i)=>({...thread,id:'old'+i,latest_turn_state:'COMPLETED',title:'历史 '+i}))]);
    if(path.endsWith('/turns'))return json(turns);
    if(path.endsWith('/items'))return json([...items.slice(0,69),prompt,...(receivedReply?items.slice(69):[])]);
    return json([]);
   });
   await page.goto((process.env.TEST_BASE_URL||'http://127.0.0.1:24767/')+'?thread=follow');

   await page.waitForFunction(()=>window.stream?.events.model_character_progress);
   const avatar=page.locator('.agent-avatar[data-running]');
   await avatar.waitFor();
   const before=await avatar.elementHandle();
   assert.equal(await page.locator('.turn').last().locator('.agent-copy').count(),0);
   receivedReply=true;
   await page.evaluate(()=>window.stream.events['item.created']({}));
   await page.locator('.agent-message.streaming .agent-copy').first().waitFor({state:'attached',timeout:6000});
   assert.ok(await avatar.evaluate((el,original)=>el===original,before));
   assert.equal(await avatar.evaluate(el=>getComputedStyle(el,'::before').animationName),'avatar-orbit, avatar-breathe');
   assert.equal(await page.locator('.agent-message.streaming .agent-copy').first()
    .evaluate(el=>getComputedStyle(el,'::after').content),'none');
   const haloSpace=await avatar.evaluate(el=>el.getBoundingClientRect().left-el.closest('.turn').getBoundingClientRect().left);
   assert.ok(haloSpace>=6,'turn must leave room for the avatar halo');
   const progress=page.getByLabel('查看执行进度',{exact:true});
   if(await progress.getAttribute('aria-expanded')!=='true')await progress.click();
   await page.waitForTimeout(750);
   const stats=await page.evaluate(async()=>{
    const start=performance.now(),typing=[];
    const input=document.querySelector('.composer textarea');
    input.focus();
    let streamed=false;const samples=new Set();
    const intervals=[];let last=0,done=false;
    function tick(t){samples.add(document.querySelector('.stream-tail')?.textContent);if(last)intervals.push(t-last);last=t;if(!done)requestAnimationFrame(tick)}
    requestAnimationFrame(tick);
    for(let i=1;i<=20;i++){
     window.stream.events.live_text_delta({data:JSON.stringify({execution_id:'e69',item_id:'m69',parts:[{sequence:i+1,text:' 增量'+i+'。'+(i===20?' **最终格式** \ue200cite\ue202turn99search2\ue201 http://localhost:4173/app':'')}]})});
     const t=performance.now();
     document.execCommand('insertText',false,'x');
     requestAnimationFrame(()=>requestAnimationFrame(()=>typing.push(performance.now()-t)));
     window.stream.events.model_character_progress({data:JSON.stringify({model_request_id:'active',response_characters:1000*i,output_characters:0})});
     await new Promise(r=>setTimeout(r,80));
     if(i===10)streamed=document.querySelector('.agent-message.streaming .agent-copy')?.textContent.includes('增量9。');
    }
    await new Promise(r=>setTimeout(r,600));done=true;
    const message=document.querySelector('.agent-message.streaming .agent-copy');
    return {streamed,updates:samples.size,typed:input.value.length,tail:message.textContent.includes('增量20。'),
     formatted:[...message.querySelectorAll('strong')].some(el=>el.textContent==='最终格式'),
     privateVisible:/turn99search2|localhost/.test(message.textContent),
     typingP95:Math.round(typing.sort((a,b)=>a-b)[18]),elapsed:Math.round(performance.now()-start),frames:intervals.length,long:intervals.filter(t=>t>50).length,max:Math.round(Math.max(...intervals)),total:document.querySelector('.agent-character-progress')?.dataset.responseCharacterCount};
   });
   console.log({width,...stats});
   assert.ok(stats.updates>40);assert.ok(stats.streamed);assert.ok(stats.formatted);assert.equal(stats.privateVisible,false);
   assert.equal(stats.typed,20);assert.ok(stats.tail);
   assert.equal(stats.total,'20000');
   assert.ok(stats.long<8,'most updates must not block animation for 50ms');
   thread.latest_turn_state=turns.at(-1).state=width<700?"AWAITING_USER":"COMPLETED";
   await page.evaluate(()=>window.stream.events.state({lastEventId:"9999"}));
   await avatar.waitFor({state:"detached",timeout:6000});
   assert.equal(await page.locator(".agent-avatar").last().evaluate(el=>getComputedStyle(el,'::before').animationName),"none");
   assert.deepEqual(errors,[]);
   await page.close();
  }
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
